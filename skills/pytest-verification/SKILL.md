---
name: pytest-verification
description: Validate a Python change with isolated Pytest evidence.
---
Choose the smallest existing suite that exercises the actual contract change, including a successful input and a boundary or rejection case. Keep test execution separately approved. Report the exit code and the tested workspace hash. A fresh code write invalidates the previous test evidence.
