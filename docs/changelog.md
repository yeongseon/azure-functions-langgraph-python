# Changelog

All notable changes to this project are documented in [CHANGELOG.md](https://github.com/yeongseon/azure-functions-langgraph-python/blob/main/CHANGELOG.md) in the repository root.

This project follows [Conventional Commits](https://www.conventionalcommits.org/) and [Keep a Changelog](https://keepachangelog.com/) conventions.

Not every tagged version has files on PyPI. [Release status](release-status.md) lists the ones that do not, what the retained records show about each, and the published version to use instead.

## Upgrade notes

### 0.13.0 upgrade notes

0.13.0 contains three breaking changes (#740, #742, #770). Each fails loudly with an
HTTP 400 or a startup `RuntimeError`. Who is affected and how to migrate:
[Adapter Reference and Migration, section "0.12.x -> 0.13.0"](adapter-reference.md#upgrading).
