#!/bin/bash
# Kept so the old install command still works: the installer for every system is install.sh at the root of the repository.
set -euo pipefail
exec bash -c 'curl -fsSL https://raw.githubusercontent.com/orenatobr/TeconmoonWiiVCInjector/main/install.sh | bash'
