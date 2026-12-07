# How MIDI of Time works on Longshot

1. **Follow the melody.** Smart mode scores non-drum parts in two-second windows by activity, register, pitch variety, chords, and track-name hints. A switching cost helps it stay on the tune as parts overlap. It can use another part to fill gaps of about 0.4 seconds or longer. One Part uses the chosen track and selects a single pitch when notes overlap.
2. **Fit the instrument.** The arranger shifts phrases by octaves where it can to preserve the shape of the tune, then shifts remaining notes individually into the Ocarina’s roughly C5–E6 range.
3. **Pick fingerings and tune the note.** The engine chooses a base button, an optional semitone modifier, and a left-stick position. It favors small movements between notes and compensates for measured pitch offsets. MIDI bends and modulation alter the stick position.
4. **Schedule articulation and breaths.** Connected notes can slur. Short releases re-attack other notes. The Longshot profile uses a 5.6-second continuous-sound planning limit and inserts an eight-frame release at 60 FPS, drawing the time out of the existing phrase.

## Longshot timing and calibration

The December 6 measurements recorded nearly linear left-stick bends at approximately −200.5, −100.2, 0, +100.0, and +198.6 cents for stick positions −1, −0.5, 0, +0.5, and +1. Continuous sound cut out after roughly 6.05 seconds. At 60 FPS, eight release frames restored the breath in those tests. Two and four frames did not. See the [instrument profile source](https://github.com/Camburgerhelpers/MIDI-of-Time/blob/v0.2.1-alpha/src/midi_of_time/engine.py).

The desktop app uses Longshot protocol 1 on the local Windows named pipe `\\.\pipe\midioftime`. The bridge schedules each step by game frame. Chunks have at most 240 steps. Rests use released buttons and a centered stick. Closing an active sequence releases its injected input.

See the [Ocarina Research Lab](https://github.com/Camburgerhelpers/MIDI-of-Time/blob/v0.2.1-alpha/docs/research/README.md) for original controller maps, charts, measurement methods, and their test conditions.
