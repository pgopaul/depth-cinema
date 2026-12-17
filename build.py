"""Builds the ready-to-run Windows folder and zip in dist/. Needs Python 3 with pip and an internet connection.

    python build.py            full build
    python build.py --model    only download the depth model, to run from source
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WORK, DIST = os.path.join(HERE, "build"), os.path.join(HERE, "dist")
MODEL = os.path.join(HERE, "models", "depth_anything_v2_small.onnx")
MODEL_URL = "https://github.com/fabio-sim/Depth-Anything-ONNX/releases/download/v2.0.0/depth_anything_v2_vits_dynamic.onnx"
MODEL_SHA = "46c4e8eeda3a27f34701831b6a2ec7753d7b38779b215acb5633424703deed8f"
PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20260718/"
              "cpython-3.12.13+20260718-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
# Versions the Windows build was tested with.
WHEELS = ["numpy==1.26.4", "opencv-python-headless==5.1.0.95", "onnxruntime-directml==1.24.4", "imageio-ffmpeg==0.8.2",
          "customtkinter==6.0.0", "darkdetect==0.8.0", "packaging==26.4", "pillow==13.0.0", "flatbuffers==26.12.11",
          "protobuf==7.37.0", "msvc-runtime==14.51.36231"]


def fetch(url, path):
    if not os.path.exists(path):
        print("Downloading", os.path.basename(path))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with urllib.request.urlopen(url) as r, open(path + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(path + ".part", path)


def model():
    fetch(MODEL_URL, MODEL)
    with open(MODEL, "rb") as f:
        if hashlib.sha256(f.read()).hexdigest() != MODEL_SHA:
            os.remove(MODEL)
            sys.exit("The depth model did not download correctly. Run this again.")


def main():
    model()
    if "--model" in sys.argv:
        return
    out = os.path.join(DIST, "Depth Cinema")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    tgz, wheels = os.path.join(WORK, "python.tar.gz"), os.path.join(WORK, "wheels")
    fetch(PYTHON_URL, tgz)
    with tarfile.open(tgz) as t:
        t.extractall(out, filter="data")
    run = os.path.join(out, "runtime")
    os.rename(os.path.join(out, "python"), run)
    subprocess.check_call([sys.executable, "-m", "pip", "download", "-q", "--no-deps", "-d", wheels, "--platform", "win_amd64",
                           "--python-version", "3.12", "--only-binary=:all:", *WHEELS])
    site = os.path.join(run, "Lib", "site-packages")
    for w in os.listdir(wheels):
        with zipfile.ZipFile(os.path.join(wheels, w)) as z:
            z.extractall(site)
    for name in os.listdir(site):                     # Microsoft runtime files belong beside python.exe
        if name.startswith("msvc_runtime"):
            data = os.path.join(site, name, "data")
            if os.path.isdir(data):
                for f in os.listdir(data):
                    if f.endswith(".dll") and not os.path.exists(os.path.join(run, f)):
                        shutil.copy(os.path.join(data, f), run)
                shutil.rmtree(os.path.join(site, name))
            elif os.path.isfile(os.path.join(site, name)):
                os.remove(os.path.join(site, name))
            else:
                shutil.rmtree(os.path.join(site, name))
        elif name.startswith("pip"):
            shutil.rmtree(os.path.join(site, name))
    for d in ("include", "libs", *(os.path.join("Lib", x) for x in ("test", "idlelib", "ensurepip", "lib2to3", "turtledemo"))):
        shutil.rmtree(os.path.join(run, d), ignore_errors=True)
    for f in os.listdir(os.path.join(site, "cv2")):
        if f.startswith("opencv_videoio_ffmpeg"):      # the app uses ffmpeg.exe instead
            os.remove(os.path.join(site, "cv2", f))

    skip = shutil.ignore_patterns("__pycache__", "*.so", "*.lib")
    for f in ("app.py", "start.py", "selftest.py"):
        shutil.copy(os.path.join(HERE, f), out)
    for f in ("README.txt", "Depth Cinema.bat", "Check my PC.bat"):      # Notepad and cmd want Windows line endings
        with open(os.path.join(HERE, f), "rb") as a, open(os.path.join(out, f), "wb") as b:
            b.write(a.read().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    for a, b in (("core", "core"), ("native", "native"), ("models", "models"), ("sample", "Sample")):
        shutil.copytree(os.path.join(HERE, a), os.path.join(out, b), ignore=skip)
    for base, dirs, _ in os.walk(out):
        for d in [d for d in dirs if d == "__pycache__"]:
            shutil.rmtree(os.path.join(base, d))
            dirs.remove(d)
    print("Zipping")
    print("Done:", shutil.make_archive(os.path.join(DIST, "Depth-Cinema-Windows"), "zip", DIST, "Depth Cinema"))


if __name__ == "__main__":
    main()
