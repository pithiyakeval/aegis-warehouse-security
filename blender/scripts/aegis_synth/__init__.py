"""Pure-Python core of the AEGIS synthetic drone-video generator.

Nothing in this package imports ``bpy``: it runs both inside Blender's bundled Python
(stdlib only) and in the project venv, where the unit tests exercise it. Modules that
need third-party packages (``scenario`` needs PyYAML, ``validation`` uses jsonschema)
import them lazily, inside the functions that need them.

Scene coordinates are a local site frame in metres (x east, y north, z up, origin at the
site datum). They are never geographic and never GPS.
"""

SCRIPT_VERSION = "1.0.0"
PLAN_FORMAT = "aegis-synth-plan/1"
GROUND_TRUTH_SCHEMA_VERSION = "1.0"
