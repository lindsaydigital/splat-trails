# Splat Trails

**Turn a locked-off video into a 3D time trail of Gaussian splats.** People walking through the shot become ribbons of repeated figures that you can orbit around, fading into white fog.

![People crossing a street, drawn as a trail of repeated Gaussian-splat figures in white fog](docs/hero.jpg)

| Swing the camera | Drop the background |
|---|---|
| ![The same trail seen from 25° to the side](docs/swing.jpg) | ![Only the trails of people and their reflections, floating in white](docs/nobg.jpg) |

**[See it live: Portland crosswalk](https://etribe.com/content/3d/SplatTrails/)** (drag to orbit; ☰ for the controls). That page was made with this tool from a 19-second iPhone clip. The same files are in [`examples/portland-crosswalk`](examples/portland-crosswalk). To open them locally, run `python3 -m http.server -d examples`, then go to http://localhost:8000/portland-crosswalk/ (browsers won't load them straight from disk).

Every frame of the video goes through Apple's [SHARP](https://github.com/apple/ml-sharp), which turns one photo into about a million 3D Gaussians. Splat Trails cuts out what moved, steadies SHARP's depth from frame to frame, and stacks the frames in time with an opacity envelope. You get a small static web page you can host anywhere.

> **Licence of the model:** SHARP's weights are licensed by Apple **for research purposes only** (non-commercial scientific research and academic development). They are not included here; the app downloads them from Apple after you accept [Apple's terms](https://github.com/apple/ml-sharp/blob/main/LICENSE_MODEL). Check that your use qualifies. See [Licences](#licences).

---

## Quick start

You need:
- a Mac with Apple Silicon (M1 or later), or a Linux/Windows machine with an NVIDIA GPU
- Python 3.10 or later
- [ffmpeg](https://ffmpeg.org)
- about 3 GB of disk for the model, plus about 40 MB per frame of video while you work

```bash
brew install ffmpeg                      # macOS; use your package manager elsewhere
git clone https://github.com/lindsaydigital/splat-trails.git
cd splat-trails
python3 -m venv .venv && source .venv/bin/activate
pip install -e .                         # installs PyTorch and Apple's SHARP code
splat-trails                             # opens the app in your browser
```

Only tested on an M1 Max Mac. On NVIDIA machines SHARP runs on CUDA; reports welcome.

## Using the app

![The app: video section with metadata, filmstrip and in/out points](docs/app_top.jpg)

1. **Video.** Create a project and drop in a clip. The app reads its length, size, frame rate and, from [Blackmagic Camera](https://www.blackmagicdesign.com/products/blackmagiccamera) or iPhone metadata, the lens. Set the in and out points on the filmstrip.
2. **Settings.** Everything that has to be decided before conversion, each with a note in the app. Live estimates show the frame count, SHARP time, disk use, splats per frame and download size. **Preview the people matte** extracts the frames (seconds) and shows what will be kept, so you can tune it before the long step.
3. **Build.** Runs the six stages with progress and time left. You can stop and resume. Change a setting later and only the stages after it rerun: a new splat density takes seconds, not another SHARP pass.
4. **Trail.** The result in the viewer. Tune the look with the sliders, press **Save this look as the default**, then **Download for hosting** for a zip of a static site (any web host: GitHub Pages, Netlify, your own server).

![Settings: sampling, lens, people matte with preview, and splat density](docs/app_settings.jpg)

Projects live in `~/SplatTrails/<name>/` (change it with `--workspace`). To open the app from a tablet on the same network, run `splat-trails app --host 0.0.0.0` and visit the Mac's address.

### Shooting tips

Most of the result is decided when you shoot.

- **Lock everything.** Use a tripod, and turn off stabilization. Lock exposure, focus and white balance. On iPhone the free Blackmagic Camera app does this and records the lens in the file. Turn off HDR video and use the 1× lens.
- **Have people cross the frame**, or walk on a diagonal. If they walk straight at the lens, the trail is seen end-on.
- **Overcast light, nothing close to the lens, little wind.** Moving shadows, branches and flags all count as "moving".
- **Leave the street empty some of the time.** The empty background is the per-pixel median, so each spot needs to be empty for more than half the clip.
- **Keep it short: 10–30 s.** SHARP takes about 6 s per frame on an M1 Max; 15 fps × 19 s = 285 frames ≈ 30 min.

### Settings

| Setting | Default | What it does |
|---|---|---|
| In / out | whole clip | The part of the video to use. |
| Frames per second | 15 | Frames taken from the video. Each one goes through SHARP. |
| Frame width | 1920 | Width of the frames given to SHARP. It works at 1536 × 1536 inside, so more adds little. |
| Focal length | from metadata, else 24 | 35 mm-equivalent lens. **Measured as** chooses iPhone (4:3 photo diagonal) or full-frame width (36 mm). A wrong value bends the depth. |
| Sensitivity | 25 | Colour difference from the empty background that counts as moving. Raise it for wind or noise. |
| Smallest blob | 0.04% | Moving areas smaller than this are dropped (leaves, flicker). |
| Ignore bright sky | 170 | Bright background in the top 45% is never "moving", so sky flickering through branches isn't kept. 0 turns it off. |
| Density | Painterly (every 3rd cell) | SHARP outputs a 768 × 768 grid per layer. Fine keeps every 2nd cell, Painterly every 3rd, Loose every 4th, Sparse every 5th. |
| Splat size | 1.2× | Splat size relative to the gaps between kept cells. 1.0 just closes them. |
| Back layer | Auto | SHARP's second layer duplicates the front 95% of the time. Auto keeps only real back sides; All doubles the splats; None keeps the front only. |
| Empty background | on | Adds the empty street as one splat behind the trails. |

### The viewer

The exported page is a static [Spark](https://sparkjs.dev) / three.js viewer. It preloads every frame, then plays.

- **Playhead, trail length, sample gap.** Which moment, how much of the past is shown, and how often a frame is drawn.
- **Front alpha, peak position, peak alpha, tail curve.** The opacity envelope from newest to oldest.
- **Stack order.** SHARP's depth for a person wobbles a few cm per frame, more than people move between samples, so neighbouring samples would interleave at random. This slides newer samples along *your* line of sight so they win the overlap, without moving anything on screen.
- **Background alpha.** Fade the empty street, or drop it to leave only the trails.
- **White fog.** Fog start and depth.
- **Mouse:** drag to orbit, scroll to zoom. **Touch:** one finger orbits, pinch zooms, double-tap returns to the original camera.

## Command line

```bash
splat-trails                                    # the app (same as `splat-trails app`)
splat-trails build clip.mov --name crosswalk --start 4 --end 23 --fps 15
splat-trails accept-license                     # read and accept Apple's model terms
```

## How it works

```
video ──ffmpeg──▶ frames ──SHARP──▶ ~1.2M Gaussians per frame ──┐
          └── per-pixel median ──▶ empty background ──SHARP──▶ ─┤
                                                                ├─▶ steady the depth scale
frames vs. background ──▶ what moved (matte) ───────────────────┤
                                                                └─▶ thin, fix, compress ──▶ SPZ + viewer
```

- **SHARP output.** Two layers of 768 × 768 Gaussians in image order. Each one reprojects onto its own pixel, so thinning is just keeping every Nth row and column.
- **Depth scale.** SHARP picks a slightly different overall scale for every frame (about ±3%), following what's in view. Most of the frame-to-frame wobble on static pixels is that one number. Dividing it out, measured on pixels that match the empty background, takes the wobble at 5 m from ~15 cm to ~1 cm. Scaling about the camera keeps the camera's own view unchanged.
- **Matte.** Pixels that differ from the empty background, kept as blobs, with bright sky excluded. It only *chooses* Gaussians; nothing is composited in 2D. Reflections in wet ground are kept, which looks nice.
- **Compression.** Thinned frames are written as [SPZ](https://github.com/nianticlabs/spz): about 10 bytes per splat, about 60 KB per frame for the example.
- **Coordinates.** Everything is in the camera's own frame with SHARP's scale. There's no camera solve or absolute scale; nothing needs it.

**Limits.**
- SHARP guesses what it can't see, so swings past ~70° show invented back sides; the viewer stops there.
- Branches against the sky throw dark blobs; the fog hides most of them.
- Real footage has noisier mattes than a test scene.

## Licences

- **This project:** [MIT](LICENSE).
- **SHARP code** (`pip install`ed from [apple/ml-sharp](https://github.com/apple/ml-sharp)): Apple's sample code licence.
- **SHARP weights:** *Apple Machine Learning Research Model*, research purposes only. Not redistributed here; downloaded from Apple at first build, after you accept the terms in the app. "Apple Machine Learning Research Model is licensed under the Apple Machine Learning Research Model License Agreement." Splat Trails is not affiliated with or endorsed by Apple.
- **Viewer:** [Spark](https://github.com/sparkjsdev/spark) and [three.js](https://threejs.org), both MIT. Their licences are in `splat_trails/web/viewer/js/licenses/`.
- **Example splats and images** (`examples/portland-crosswalk`, `docs/*.jpg`): © the author, not covered by the MIT licence. They were made with SHARP and come with its research-only terms.

## Credits

Inspired by vinils' *(x,y,z,t) = 4D* time-trail pieces.
