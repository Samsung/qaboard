"""The server's clones of the projects' git repositories"""
from .config import qaboard_data_git_dir
from .git_hosts import git_hosts
from .git_utils import Repos

repos = Repos(git_hosts, qaboard_data_git_dir)
