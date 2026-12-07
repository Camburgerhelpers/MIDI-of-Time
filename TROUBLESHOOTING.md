# Longshot troubleshooting

Start with the [quick start](README.md#quick-start) and the built-in demo.

## Connection status

| Status | What to check |
| --- | --- |
| **Longshot bridge not connected** | Start the actual game through Longshot. Add `HOS_CONTROL=midioftime` to the active profile’s `longshot_env.txt` and restart the game. |
| **Longshot bridge access denied** | Use the same Windows account and privilege level for Longshot and MIDI of Time. Starting both normally is usually simplest. |
| **Connected … (untested)** | The bridge answered. Load your save and take out the Ocarina before pressing Play. |
| **Connected … fix setup** | Follow the message in the app. Check Switch 2, the five None note bindings, and a 60 FPS cap. Also verify Classic in the game’s own Options. |
| **Incompatible Longshot bridge** | Confirm Longshot v4.0.0 and control bridge protocol 1. |

## Playback and controllers

- **Link stays silent, plays wrong notes, or moves a menu.** Press Stop and take out the Ocarina. Check both sets of Ocarina options and confirm your controller is connected as Player 1.
- **The controller shortcuts do nothing.** They require XInput and work only while playing or paused. Check the controller kill switch entry in `data\midi-of-time.log`. Use the desktop Stop button if needed.
- **The app picked the wrong part.** Try **One Part**, then select the melody track in **Advanced…**.
- **A MIDI will not load.** Try the original demo. If it works, report the file error with a shareable example.
- **Long notes have gaps or the timing is off.** Planned breaths last about 0.13 seconds. Check the 60 FPS cap. If dropouts last seconds, attach `data\last-playback.txt`.
- **Library search takes a long time.** The first search can take time on a large unindexed folder. Optional [Everything](https://www.voidtools.com/) integration uses `es.exe` for faster search. You can open a known MIDI directly while troubleshooting library search.
- **The phone remote does not load.** Enable it in Settings and restart the app. Put both devices on the same private network and use the current address and PIN. If Windows prompts for network access, use private networks only.

## Download and checksum

Download the ZIP and its `.sha256` file from the [official release](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/tag/v0.2.1-alpha). Compare the hash from PowerShell with the first value in the checksum file.

```powershell
Get-FileHash -Algorithm SHA256 .\MIDI-of-Time-0.2.1-alpha-win64.zip
Get-Content .\MIDI-of-Time-0.2.1-alpha-win64.zip.sha256
```

The alpha is unsigned. Verify the official download if Windows SmartScreen shows a warning. If the app cannot start, extract the whole ZIP and check that `_internal` is beside `MIDI of Time.exe`.

## Reporting bugs

Open a [GitHub issue](https://github.com/Camburgerhelpers/MIDI-of-Time/issues) with the app version, Longshot version, Windows version, frame-rate cap, status message, and steps to reproduce.

Look for `data\midi-of-time.log` and `data\last-playback.txt` beside the executable. A read-only install falls back to `%LOCALAPPDATA%\MIDI of Time`. Remove personal paths from log excerpts. Keep your settings file private because it can contain the remote PIN. Include the MIDI only if you have permission to share it.
