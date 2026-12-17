DEPTH CINEMA
Turns ordinary videos into 3D for a Quest headset. Everything runs on this PC; nothing is uploaded.

START
1. Extract the whole zip to a folder, for example C:\Depth Cinema.
2. Double-click "Depth Cinema.bat". If Windows shows a blue warning, choose More info, then Run anyway.
   It appears because the app is home-made and not signed by a company.
3. "Check my PC.bat" tells you whether your graphics card is being used, and the speed to expect.

USE
1. Add videos. You can also drag them onto "Depth Cinema.bat".
2. Drag the sliders while watching "3D wiggle". 2.0 Natural suits most films.
3. Make a 30-second test and watch it in the headset before converting a whole film.
4. Press Convert to 3D. The PC stays awake until it is finished.

WATCH ON THE QUEST
Press "Send to Quest", type the address shown into the Quest browser, and tap the video to download it.
If Windows asks, allow access on private networks. Press "Stop sharing" when you are done.
Then open it in your player (Moon VR Player, 4XVR, SKYBOX) and choose:
  Full SBS  ->  3D, side by side, full
  Half SBS  ->  3D, side by side, half
Pick the flat screen mode, not 180 or 360.

IF SOMETHING GOES WRONG
Slow, or "Using the processor": update your NVIDIA driver and run "Check my PC.bat" again.
Details are written to %APPDATA%\Depth Cinema\log.txt
Copy-protected films (streaming downloads, most discs) cannot be opened.

BUILT WITH
Depth Anything V2 Small (Apache 2.0), ONNX export by fabio-sim; ONNX Runtime DirectML (MIT); OpenCV (Apache 2.0);
FFmpeg (GPL, ffmpeg.org); Python; NumPy; Pillow; CustomTkinter. Source code for this app is in this folder.

SAMPLE
Sample\Big Buck Bunny: (c) Blender Foundation, www.bigbuckbunny.org, CC BY 3.0, converted to 3D with this app.
