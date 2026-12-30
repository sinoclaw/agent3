# Log report
Write a JSON object to `answer.txt` with keys:
- `total_requests`: number of log lines
- `count_5xx`: number of requests whose status code is >= 500
- `top_path`: the request path (without query string) with the most requests; ties -> lexicographically smallest
- `top_path_count`: the number of requests for `top_path`
