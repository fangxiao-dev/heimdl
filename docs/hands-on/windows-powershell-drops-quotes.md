# Windows PowerShell 5.1 breaks JSON arguments

**Symptom.** `tb.py update '{"space": ...}'` answers that it needs a JSON object.

**Cause.** Windows PowerShell 5.1 drops the double quotes inside an argument, and also drops empty string arguments.

**What to do.** Use PowerShell 7 or a POSIX shell. In 5.1, save the JSON to a UTF-8 file and pipe it in: `cmd /c "python src\heimdl\tb.py update - < space.json"`.
