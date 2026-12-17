# Depth Cinema

Turns ordinary videos into 3D for a Meta Quest headset. It runs on your own Windows PC: no uploads, no subscription, no length limit.

![The Depth Cinema window, with a video preview and the 3D settings](docs/screenshot.png)

## What it does

- Estimates the depth of every frame with Depth Anything V2 Small, then builds a left-eye and a right-eye picture.
- Keeps depth steady inside a shot and resets it when the scene cuts.
- Previews the 3D effect on a normal monitor before you convert anything.
- Makes a 30-second test and estimates how long the whole video will take.
- Keeps the original sound and text subtitles, and brings HDR films into the normal range.
- Sends finished videos to the headset's browser over home Wi-Fi, when you turn that on.

## Run it on Windows

Build the app with `python build.py` (Python 3.12 or newer), then open `dist/Depth Cinema/Depth Cinema.bat`.
The first build downloads about 250 MB. `Check my PC.bat` shows whether your graphics card is being used and the speed to expect.
Everyday instructions are in [README.txt](README.txt).

## Run it from source

```
python build.py --model
pip install numpy opencv-python-headless onnxruntime-directml imageio-ffmpeg customtkinter pillow
python start.py
```

On Linux, use `onnxruntime` instead of `onnxruntime-directml`, and first compile the 3D step:
`gcc -O3 -ffast-math -shared -fPIC -o native/warp.so native/warp.c -lm`

`native/warp.dll` is built from `native/warp.c`:
`python -m ziglang cc -target x86_64-windows-gnu -O3 -mcpu=x86_64_v3 -shared -s -o native/warp.dll native/warp.c`

## How the code is laid out

| File | Job |
|---|---|
| `app.py` | The window |
| `core/depth.py` | Depth model, flicker control, scene cuts |
| `core/stereo.py`, `native/warp.c` | Left and right views |
| `core/video.py` | Reading, converting and saving video |
| `core/share.py` | Sending to the headset |
| `build.py` | Makes the Windows folder and zip |

## Status

Tested with normal, HDR and subtitled videos using the Windows build under Wine, on the processor.
Conversion on a real graphics card through DirectML has not been confirmed yet. If the card fails its start-up check, the app uses the processor, which is much slower.

Copy-protected videos cannot be opened.

## Credits

[Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2) Small (Apache 2.0),
[ONNX export](https://github.com/fabio-sim/Depth-Anything-ONNX) by fabio-sim, ONNX Runtime, OpenCV, FFmpeg, NumPy, Pillow and CustomTkinter.
Sample video and screenshot: Big Buck Bunny, © Blender Foundation, [CC BY 3.0](https://www.bigbuckbunny.org).
