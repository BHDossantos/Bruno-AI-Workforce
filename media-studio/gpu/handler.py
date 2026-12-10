"""RunPod serverless worker: one job = one finished video.

Input:  {"spec": <scene script as a dict, same shape as scripts/*.yaml>,
         "assets": {"name.png": "https://...", ...},       # files the spec refers to by name
         "upload_url": "https://...presigned PUT..."}       # optional; else the mp4 comes back base64
Output: {"report": {...}, "video_b64": "..."} or {"report": {...}, "uploaded": true}

Scale to zero when idle, so there is no charge between batches (only the network volume).
"""
import base64, os, tempfile, urllib.request
from pathlib import Path

import runpod
import yaml

from studio.assemble import Spec, build


def handler(job):
    inp = job["input"]
    work = Path(tempfile.mkdtemp(dir=os.environ.get("JOB_DIR", "/tmp")))
    for name, url in (inp.get("assets") or {}).items():
        urllib.request.urlretrieve(url, work / Path(name).name)
    (work / "spec.yaml").write_text(yaml.safe_dump(inp["spec"]))
    spec = Spec.load(work / "spec.yaml")
    out = work / "out.mp4"
    report = build(spec, out, work / "build")
    if inp.get("upload_url"):
        req = urllib.request.Request(inp["upload_url"], data=out.read_bytes(), method="PUT",
                                     headers={"Content-Type": "video/mp4"})
        urllib.request.urlopen(req).read()
        return {"report": report, "uploaded": True}
    return {"report": report, "video_b64": base64.b64encode(out.read_bytes()).decode()}


if __name__ == "__main__":
    runpod.serverless.start({"handler": handler})
