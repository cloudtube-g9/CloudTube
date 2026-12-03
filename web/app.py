from flask import Flask, render_template

app = Flask(__name__)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/upload")
def upload():
    return render_template("upload.html")


@app.get("/watch/<video_id>")
def watch(video_id):
    return render_template("watch.html", video_id=video_id)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}, 200


if __name__ == "__main__":
    app.run(debug=True, port=5000)
