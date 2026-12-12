# The replay oracle

`replay.py` recomputes the expected diff of every case from its `case.json`, with the standard library only, and compares it
with the hand-written expectation (`tests/expected/matrix.tsv`, each `expected.json`). `check.py` is what the `oracle`
service runs: a content walk of the container's filesystem (nothing of the engine may be present, under any name), the mount
table, the isolation of Python, and then the replay. `manifest.py` is the walk, shared by the image build and the check.
