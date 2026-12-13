# Historical four-file canary

These are the original, frozen build and ownership inputs for the earlier
source-only canary. Its Google Services smoke test stopped at an outdated
backend source pin before it could exercise the service. This generation
is retained for verification and owned restoration. It has no selected
public installer entry.

`python3 -B package.py` reproduces the original 144-member helper with
SHA-256 `84aa58d37535d6dc22dffc15aa224ba74fd23c0c9577e8a99604e00894d5b16d`.
Use the original owner, matching reader, quiescence and preservation
checks for any restoration of this generation. Retain the completed
operation and its physical restoration receipts. The successor installer
uses the original observation code to verify them before admitting the
restored source128 parent.

For the five-file candidate and normal installer see
[the successor](../functional-successor/README.md).
