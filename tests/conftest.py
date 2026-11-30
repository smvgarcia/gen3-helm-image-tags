# SPDX-License-Identifier: Apache-2.0
"""Make the scripts importable from the tests.

The tools are plain scripts, not an installed package, so put the repository
root (gen3_helm_images.py, image_ages.py) and the notifications folder
(weekly_slack_report.py) on the import path.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "creating_image_tag_notifications")]
