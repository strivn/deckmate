# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy", "openai>=2", "pillow>=13", "pytest", "python-dotenv", "scipy"]
# [tool.uv]
# exclude-newer = "2026-12-10T00:00:00Z"
# ///

import sys
from pathlib import Path

import pytest

sys.exit(pytest.main([str(Path(__file__).parent), *sys.argv[1:]]))
