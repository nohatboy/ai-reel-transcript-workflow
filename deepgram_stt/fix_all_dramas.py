from src.deepgram_stt.srt import normalize_index_digits, validate
import glob
import os

drama_dirs = glob.glob(r'D:\Projects2\ai-reel-transcript\downloads\dramas\*')
fixed_count = 0
for drama in drama_dirs:
    fa_files = glob.glob(drama + r'\*.fa.srt')
    for f in fa_files:
        content = open(f, 'r', encoding='utf-8').read()
        ok, reason = validate(content, 'fa')
        if not ok:
            # compute FIRST, then write atomically — opening in-place before the
            # transform once truncated 21 fa files to 0 bytes when the
            # transform raised mid-write (bug found 2026-11-11)
            fixed = normalize_index_digits(content)
            if len(fixed.strip()) < len(content.strip()):
                print(f'SKIP (transform would shrink): {f}')
                continue
            tmp = f + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as out:
                out.write(fixed)
            os.replace(tmp, f)
            print(f'FIXED: {f}')
            fixed_count += 1
print(f'Total fixed: {fixed_count}')