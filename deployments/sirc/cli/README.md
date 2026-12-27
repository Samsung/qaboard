# Moved: qaboard-site-sirc
The SIRC site package lives in its site repository, `qaboard-site-sirc` (`sirc/cli`). Update your requirements:
```diff
- qaboard-site-sirc @ git+ssh://git@gitlab-srv/common-infrastructure/qaboard#subdirectory=deployments/sirc/cli
+ qaboard-site-sirc @ git+ssh://git@gitlab-srv/common-infrastructure/qaboard-site-sirc#subdirectory=sirc/cli
```
Until then, the old requirement still installs the current package: `redirect_backend.py` builds it from the site
repository's default branch. To be removed once nobody installs from here.
