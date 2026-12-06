"""CloudWatch 自訂指標：先累積在記憶體，每 30 秒批次送出，省 API 呼叫。

命名空間 CloudTube/Transcode；指標清單見 worker/docs/design.md 第 6.1 節。
"""

import datetime
import logging
import threading

log = logging.getLogger("cloudtube.metrics")


class Metrics:
    def __init__(self, session, namespace, flush_seconds=30):
        self.cw = session.client("cloudwatch")
        self.namespace = namespace
        self._buf, self._lock = [], threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, args=(flush_seconds,), name="metrics", daemon=True
        )
        self._thread.start()

    def put(self, name, value, unit="Count", **dims):
        datum = {
            "MetricName": name,
            "Value": float(value),
            "Unit": unit,
            "Timestamp": datetime.datetime.now(datetime.UTC),
        }
        if dims:
            datum["Dimensions"] = [{"Name": k, "Value": str(v)} for k, v in dims.items()]
        with self._lock:
            self._buf.append(datum)

    def flush(self):
        with self._lock:
            buf, self._buf = self._buf, []
        for i in range(0, len(buf), 20):
            try:
                self.cw.put_metric_data(Namespace=self.namespace, MetricData=buf[i : i + 20])
            except Exception:  # noqa: BLE001  指標送不出去不能影響轉檔
                log.exception("put_metric_data 失敗，丟棄 %d 筆", len(buf[i : i + 20]))

    def _loop(self, every):
        while not self._stop.wait(every):
            self.flush()

    def close(self):
        self._stop.set()
        self.flush()
