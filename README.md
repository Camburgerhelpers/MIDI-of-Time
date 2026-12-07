# MIDI of Time

**Turn a MIDI file into a performance on Link’s Ocarina in Longshot.** MIDI of Time arranges a melody for the instrument and sends timed controller input. Longshot plays the game’s own Ocarina sound.

## Download

**[Download MIDI of Time v0.2.1-alpha for Windows (64-bit ZIP)](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/download/v0.2.1-alpha/MIDI-of-Time-0.2.1-alpha-win64.zip)**

[SHA-256 checksum](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/download/v0.2.1-alpha/MIDI-of-Time-0.2.1-alpha-win64.zip.sha256) · [Release notes](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/tag/v0.2.1-alpha)

## Quick start

You’ll need Windows x64, your own copy of the game, and [Longshot v4.0.0](https://longshot.magicbean.dev/install/) set up and running. This alpha targets a 60 FPS game cap. See [compatibility](COMPATIBILITY.md) for the full setup requirements.

1. Extract the whole ZIP to a writable folder. Keep `MIDI of Time.exe` and the `_internal` folder together. The ZIP includes Python and the rest of the app’s runtime.
2. In the Longshot installation, open `data\profiles\default\longshot_env.txt` or the corresponding file for your active profile. Create the text file if missing. Add `HOS_CONTROL=midioftime` and keep any other lines. Start or restart the game through Longshot.
3. In the **game’s Options**, set **Swap Ocarina-Playing Controls** to **Classic**. This option appears once you have an Ocarina.
4. In the **Longshot F1 menu**, set **Controls → Ocarina controls** to **Switch 2**, set each Ocarina note row (L, R, A, Y, X) under **Controls → Controller** to **None**, and set **Graphics → Game frame rate cap** to **60**.
5. Run **MIDI of Time.exe** with the same Windows account and privilege level as Longshot. With Longshot v4.0.0, expect **Connected: Longshot v4.0.0 (untested)**. This is the app’s label when the bridge connects without an entry in its verified-version list. If you see **fix setup** or another status, see [connection troubleshooting](TROUBLESHOOTING.md#connection-status).
6. Load your save, take out the Ocarina, select **MIDI of Time - Demo** in **My songs**, and press **Play**. Once you’ve heard the demo, use **Open a MIDI file…** to try your own song.

**Only press Play while Link is ready to play notes.** The app cannot detect when Link puts the Ocarina away or a menu interrupts him. Click **Stop** or use the XInput stop shortcut to release input.

## How it plays your MIDI

- **Follow the tune.** Smart mode can follow the melody between tracks and fill gaps from another part. One Part lets you select the track yourself.
- **Fit the Ocarina.** The arranger shifts whole phrases by octaves where possible and compensates for the instrument’s pitch offsets.
- **Keep the expression.** Slurs connect notes without a fresh attack. The engine reads MIDI pitch bend and modulation. The Longshot profile plans breaths within a 5.6-second limit and uses an eight-frame release at 60 FPS, about 0.13 seconds.
- **Shape a performance.** Adjust speed, transpose, start point, tuning, slurs, vibrato, and gap filling. Use **Apply** to try the selected settings, or **Save as this song’s default** to remember them for a file in My songs.

## Playback controls

Use Play, Pause, Resume, Stop, or Next from the desktop. Open a MIDI directly, add files to Songs, or search your library. The song table displays file name, parent folder, and size. Click a column heading to sort. Drag a column boundary to resize that column, or double-click the boundary to fit the visible list’s contents. The app remembers column widths, window size, and the pane divider when you close it. Drag the divider between the song table and the playback panel to give either pane more space. Favorites and Recent are stored with this copy of the app. Optional Everything integration speeds up library search.

| XInput D-pad | During playback or pause |
| --- | --- |
| ↑ Up | Pause or resume |
| ↓ Down | Stop |
| ← Left or Right → | Stop and release injected input |

While stopped or paused, click the playback meter to choose a jump point. Press **Play From** to start on the note at that point. Click again to move the point, or press **Stop** to clear it. If you set **Start at** in Advanced, the bar jumps within the prepared section. Pause before clicking during playback.

The shortcuts never start a song. Keep next-song autoplay off while browsing game menus.

To control playback from your phone, enable **Phone remote** in **Advanced… → Settings…**, then restart MIDI of Time. Open the address shown in the app on the same private network and enter the PIN. Both the remote and autoplay are off by default.

A compatible application can use `"MIDI of Time.exe" --open-midi "C:\path\to\song.mid"`. This loads the file without starting playback and asks before replacing an active or paused song.

## FAQ

**Can Link play chords?** The Ocarina plays one note at a time. Try One Part if Smart mode follows the accompaniment. Very fast passages can skip notes and wide melodies may jump octaves.

**Where are my favorites in a fresh extraction?** Settings, the library path, and favorites are local to each portable copy. Use **Advanced… → Settings…** to set your MIDI folder.

**Why is the connection labeled “untested”?** The bridge responded, but that Longshot version has no verified compatibility entry. See [compatibility](COMPATIBILITY.md) and [connection troubleshooting](TROUBLESHOOTING.md#connection-status).

**Why does Windows show a SmartScreen warning?** The alpha is unsigned. Use the official release and [verify the ZIP’s checksum](TROUBLESHOOTING.md#download-and-checksum).

**Where do I report an issue?** Use [GitHub Issues](https://github.com/Camburgerhelpers/MIDI-of-Time/issues). See [what to include](TROUBLESHOOTING.md#reporting-bugs).

## Ocarina Research Lab

[Longshot performance engine](https://github.com/Camburgerhelpers/MIDI-of-Time/blob/v0.2.1-alpha/docs/HOW-IT-WORKS.md) · [Ocarina Research Lab](https://github.com/Camburgerhelpers/MIDI-of-Time/blob/v0.2.1-alpha/docs/research/README.md)

The lab preserves controller maps, frequency and stick-bend measurements, breath experiments, and community song sources with their original test conditions.

## Project history

Longshot is the sole target for current and future MIDI of Time development. The [Fritchii v0.1.1-alpha](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/tag/v0.1.1-alpha) and [v0.1.0-alpha](https://github.com/Camburgerhelpers/MIDI-of-Time/releases/tag/v0.1.0-alpha) releases remain available. The [Fritchii-era README](https://github.com/Camburgerhelpers/MIDI-of-Time/blob/v0.1.1-alpha/README.md) preserves the original screenshot and showcase link.

## Building from source

Use Python with Tkinter. From the repo root, run `python tests/test_offline.py` for offline checks or `.\build\build.ps1` in PowerShell 7 to build the portable ZIP. To launch the app from source, run `python -m midi_of_time` from `src`.

## Credits and licensing

[Credits](CREDITS.md) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

MIDI of Time includes an original generated demo. Use your own game and MIDI files. The project is independent of Nintendo.
