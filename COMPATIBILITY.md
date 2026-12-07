# Longshot compatibility

MIDI of Time v0.2.1-alpha targets **Longshot v4.0.0 on Windows x64**, with a **60 FPS game cap** and **control bridge protocol 1**. Longshot is the sole target for current and future releases.

| Requirement | Setting |
| --- | --- |
| Longshot profile | `HOS_CONTROL=midioftime` in the active profile’s `longshot_env.txt` |
| Game options | Swap Ocarina-Playing Controls = Classic |
| Longshot controls | Ocarina controls = Switch 2 and Ocarina note rows L/R/A/Y/X = None |
| Longshot graphics | Game frame rate cap = 60 |
| Windows process privileges | Both programs under the same account and privilege level |
| Controller shortcuts | XInput-compatible controller |

The amber **Connected … (untested)** status means a compatible bridge answered and playback is available. The red **Incompatible Longshot bridge** status means the required protocol did not answer successfully.

See the [setup steps](README.md#quick-start) and [troubleshooting guide](TROUBLESHOOTING.md#connection-status).
