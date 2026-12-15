from worldwide_tv_epg import cli


def test_grab_problems_counts_empty_requests_and_keeps_distinct_errors():
    stdout = '\n'.join([
        '\x1b[36mi\x1b[39m   [1/3] canalplus.com (fr) - re#160088 - Dec 15, 2026 (0 programs)',
        '    ERR: Request failed with status code 403',
        '\x1b[36mi\x1b[39m   [2/3] canalplus.com (fr) - re#160088 - Dec 16, 2026 (0 programs)',
        '    ERR: Request failed with status code 403',
        '\x1b[36mi\x1b[39m   [3/3] canalplus.com (fr) - #364 - Dec 15, 2026 (7 programs)',
        '[success] done in 00h 00m 01s',
    ])
    stderr = 'AxiosError: timeout of 5000ms exceeded\n(node:1) [DEP0169] DeprecationWarning: `url.parse()` and errors'
    assert cli.grab_problems(stdout, stderr) == [
        '2 of 3 requests gave no programme',
        'ERR: Request failed with status code 403',
        'AxiosError: timeout of 5000ms exceeded',
    ]


def test_grab_problems_says_nothing_for_a_clean_grab():
    stdout = '   [1/1] canalplus.com (fr) - #364 - Dec 15, 2026 (7 programs)\n[success] done in 00h 00m 01s'
    assert cli.grab_problems(stdout, '') == []
