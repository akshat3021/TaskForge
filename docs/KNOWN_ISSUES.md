# Known issues

## Windows worker shutdown

A 15-second attempt completed and the worker returned to the prompt; a previous 30-second attempt lost confirmed ownership. Exact signal/exit-code and forced cancellation verification remain open. Linux signal behavior was tested. See [test report](TEST_REPORT.md).

### Verify Ctrl+C on Windows (partial evidence)

With the API running (`TASKFORGE_ENABLED_TASKS` including `demo.sleep`) and PowerShell windows A (worker) and B (commands), prepare `$headers` containing the development bearer key in B as above:

1. A: `.venv\Scripts\python.exe -m taskforge.worker --name ctrlc-test`
2. B: `$job = Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/jobs -ContentType "application/json" -Headers $headers -Body '{"task_type":"demo.sleep","payload":{"seconds":20}}'`
3. When A logs `attempt started`, press **Ctrl+C once** in A. Expect: the process keeps running, logs `attempt finished` after about 20 s, then exits and returns to the prompt. In A, `echo $LASTEXITCODE` should print 0. In B, `Invoke-RestMethod http://127.0.0.1:8000/api/v1/jobs/$($job.id) -Headers $headers` shows `SUCCEEDED`.
4. Check the worker row: `psql -U taskforge -d taskforge -c "select name, shutdown_state from workers order by registered_at desc limit 1"` shows `STOPPED`.
5. Repeat with `"seconds":30` and press Ctrl+C **twice** a few seconds apart. Expect the job to become `RETRY_WAIT` with `last_error` "Cancelled by worker shutdown", and the worker to exit.

Record any deviation in the test report (for example `uv run` exiting before the worker has finished, or a nonzero exit code).
