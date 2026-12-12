"""Non-identifying festival analytics: falls, crowd density, operator alerts.

Hard rule from the design doc: nothing in this package may recognise, identify or re-identify people. It must never
import a face model or library (tests/analytics/test_no_faces.py fails the build if it does). Tracking is per camera only.
The face-recognition feature of this project lives in app/engine.py, matcher.py and pipeline.py and is separate.
"""
