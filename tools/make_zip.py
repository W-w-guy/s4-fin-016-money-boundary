# -*- coding: utf-8 -*-
import os
import sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from kitlib import pack as PK
if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(ROOT),
                                                             os.path.basename(ROOT) + ".zip")
    sys.exit(PK.build(ROOT, out))
