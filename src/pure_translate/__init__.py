"""Pure Translate.

A local tool: read the locale files out of git, edit them in a grid, and open a
pull request. No server to deploy, no database, no credentials of its own -- it
borrows the ones `git` and `gh` already hold for whoever is running it.
"""

__version__ = "0.1.0"
