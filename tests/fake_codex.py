"""Stands in for the Codex CLI in the tests. FAKE_CODEX=ok|limit|fail picks what it does."""
import datetime
import os
import time
import sys

args = sys.argv[1:]
prompt = sys.stdin.read()
out = args[args.index('-o') + 1]
with open(os.path.join(os.path.dirname(out), 'argv.txt'), 'w') as f:
    f.write(os.getcwd() + '\n')
    f.write('\n'.join(args))
mode = os.environ.get('FAKE_CODEX', 'ok')
print('session id: 0199aaaa-bbbb-cccc-dddd-eeeeffff0000')
if mode == 'no-output':
    sys.exit(0)
if mode == 'ok':
    open(out, 'w').write('answer to: ' + prompt.splitlines()[0])
    print('tokens used\n12,345')
    sys.exit(0)
if mode in ('limit', 'partial'):
    retry = datetime.datetime.fromtimestamp(time.time() + 7200)
    month = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()[retry.month - 1]
    period = 'PM' if retry.hour >= 12 else 'AM'
    with open(out, 'w') as answer:
        if mode == 'partial':
            answer.write('incomplete')
    print(f'ERROR: usage limit. Try again at {month} {retry.day}, {retry.year} '
          f'{retry.hour % 12 or 12}:{retry.minute:02d} {period}')
    sys.exit(1)
print('something broke')
sys.exit(1)
