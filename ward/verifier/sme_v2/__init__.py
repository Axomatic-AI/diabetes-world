"""AI SME V2 (S, weight 0.30). The other files here are the frozen ones, byte for byte (hashes: verifier/grader.sha256): do
not edit them. This file only lets them find the packet code under its old package name."""
import sys

import ward_verifier
from ward_verifier import sme

sys.modules.setdefault("dward_verifier", ward_verifier)
sys.modules.setdefault("dward_verifier.sme", sme)
