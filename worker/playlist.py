"""HLS 播放清單：把每段的播放清單串成一份，合併時不重新編碼。"""

import math

from ffmpeg_cmd import LADDER

AUDIO_GROUP = "aud"
AUDIO_PLAYLIST = "audio/index.m3u8"


def segment_names(playlist_text):
    return [
        ln.strip() for ln in playlist_text.splitlines() if ln.strip() and not ln.startswith("#")
    ]


def merge_chunk_playlists(chunk_playlists):
    """chunk_playlists：依段號排好的 m3u8 文字。回傳合併後的 VOD 播放清單。

    不加 #EXT-X-DISCONTINUITY：切割與轉檔都保留原始時間戳（-copyts），
    各段在時間軸上首尾相接，對播放器來說就是一條連續的串流。
    """
    body, max_dur = [], 0.0
    for n, text in enumerate(chunk_playlists):
        lines = [ln.strip() for ln in text.splitlines()]
        found = False
        for i, line in enumerate(lines):
            if line.startswith("#EXTINF:"):
                max_dur = max(max_dur, float(line[8:].split(",")[0]))
                body += [line, lines[i + 1]]
                found = True
        if not found:
            raise ValueError(f"第 {n} 段的播放清單沒有任何片段")
    head = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{math.ceil(max_dur)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
    ]
    return "\n".join(head + body + ["#EXT-X-ENDLIST"]) + "\n"


def build_master(renditions, resolutions, has_audio=True):
    """有聲音時，聲音是獨立音軌（EXT-X-MEDIA），每種畫質都引用同一條音軌。"""
    out = ["#EXTM3U", "#EXT-X-VERSION:4" if has_audio else "#EXT-X-VERSION:3"]
    if has_audio:
        out.append(
            f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="{AUDIO_GROUP}",NAME="audio",'
            f'DEFAULT=YES,AUTOSELECT=YES,URI="{AUDIO_PLAYLIST}"'
        )
    for rend in renditions:
        r = LADDER[rend]
        codecs = r["avc"] + (",mp4a.40.2" if has_audio else "")
        res = resolutions.get(rend)
        attrs = f"BANDWIDTH={r['bandwidth']}" + (f",RESOLUTION={res}" if res else "")
        attrs += f',CODECS="{codecs}"'
        if has_audio:
            attrs += f',AUDIO="{AUDIO_GROUP}"'
        out += [f"#EXT-X-STREAM-INF:{attrs}", f"{rend}/index.m3u8"]
    return "\n".join(out) + "\n"
