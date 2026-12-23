"""
For backward-compatibility: once qaboard was imported as "import qatools"
Inspired by https://stackoverflow.com/a/24324577/5993501
"""
import sys
import qaboard
import qaboard.config # `import qaboard` doesn't import it (qaboard/__init__.py), and it's aliased below

import warnings
warnings.warn(
    "The 'qatools' package is deprecated. Please use 'qaboard' instead.",
    DeprecationWarning,
    stacklevel=2,
)

modules = [
    # user only ever used config... 
    'qaboard',
    'qaboard.config',
    # 'qaboard.check_for_updates',
    # 'qaboard.utils',
    # 'qaboard.conventions',
    # 'qaboard.iterators',
    # 'qaboard.qa',
    # 'qaboard.lsf',
    # 'qaboard.api'
]
for m in modules:
    sys.modules[m.replace('qaboard', 'qatools')] = sys.modules[m]

