# What mac-geek takes from other projects

No source file was copied whole. These parts draw on work under the MIT licence.

| Part | Source |
|---|---|
| The list of places in `core/diagnosis/places.py` and the question of what it costs to get each one back | [macos-cleanup](https://github.com/GovindMalviya/macos-cleanup), [whyslow](https://github.com/cyberbandityt/whyslow), copyright notices below |
| The sensor chip calls and fan steps in `core/smc.py` and `core/fankeeper.py`, and the temperature keys and averages in `core/sensors.py` | [Stats](https://github.com/exelban/stats), copyright (c) 2019 Serhiy Mytrovtsiy, licence text below |
| The name of the permission by macOS version in `core/native.py` and `companion/helper.swift` | [Peekaboo](https://github.com/openclaw/Peekaboo), copyright notice below |

Ideas without code came from s1 and mac-control-mcp.

The banner is set in Instrument Sans, under the SIL Open Font License in `tools/banner/InstrumentSans-OFL.txt`.

## Licence of these projects

All four use the MIT licence with the same text. Only the copyright line differs.

```text
MIT License

Copyright (c) 2019 Serhiy Mytrovtsiy (Stats)
Copyright (c) 2026 Govind Malviya (macos-cleanup)
Copyright (c) 2026 Aayush Poudel (whyslow)
Copyright (c) 2025 Peter Steinberger (Peekaboo)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
