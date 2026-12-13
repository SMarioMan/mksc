#!/usr/bin/env python3
"""Generate prefixed restored-audio bank/wave assembly so both Stock and Restored
instrument banks coexist in a single ROM and can be toggled at runtime.

Reads data/restored-audio/manifest.json and its 38 generated .s files without
modifying them, emitting build-ring/restored-banks.s with:
  - Every exported symbol prefixed with `restored_`
  - References to `wave_080` rewritten to `restored_wave_080`
  - Unique per-file local section labels `.LrestoredAudioSection_<idx>`
  - `gRestoredBankRemap[]` table mapping each stock bank pointer to its restored copy
"""
import argparse
import json
from pathlib import Path
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()

    manifest = json.loads((args.input_dir / 'manifest.json').read_text())
    changed = manifest['changed_objects']

    # First pass: collect all exported symbols defined across the 38 restored files.
    exported = set()
    file_texts = []
    for obj in changed:
        s_path = args.input_dir / obj.replace('.o', '.s')
        text = s_path.read_text()
        file_texts.append((obj, text))
        for m in re.finditer(r'^\.global\s+(\S+)', text, re.MULTILINE):
            exported.add(m.group(1))

    out_lines = [
        '@ Auto-generated dual-audio restored banks (Stock + Restored runtime toggle).',
        '.section .rodata',
        '.balign 4',
    ]
    bank_pairs = []

    for idx, (obj, text) in enumerate(file_texts):
        local_sec = f'.LrestoredAudioSection_{idx}'
        out_lines.append(f'@ --- {obj} ---')
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith('.section '):
                out_lines.append('.section .rodata')
                continue
            if stripped == '.LrestoredAudioSection:':
                out_lines.append(f'{local_sec}:')
                continue
            if '.LrestoredAudioSection' in line:
                line = line.replace('.LrestoredAudioSection', local_sec)
            m_glob = re.match(r'^(\s*)\.global\s+(\S+)$', line)
            if m_glob:
                sym = m_glob.group(2)
                out_lines.append(f'{m_glob.group(1)}.global restored_{sym}')
                if '/bank/' in obj and sym.startswith('bank_'):
                    bank_pairs.append((sym, f'restored_{sym}'))
                continue
            m_lbl = re.match(r'^(\s*)([A-Za-z_][A-Za-z0-9_]*):$', line)
            if m_lbl and m_lbl.group(2) in exported:
                out_lines.append(f'{m_lbl.group(1)}restored_{m_lbl.group(2)}:')
                continue
            m_ref = re.match(r'^(\s*\.4byte\s+)([A-Za-z_][A-Za-z0-9_]*)(.*)$', line)
            if m_ref and m_ref.group(2) in exported:
                out_lines.append(f'{m_ref.group(1)}restored_{m_ref.group(2)}{m_ref.group(3)}')
                continue
            out_lines.append(line)

    out_lines += [
        '.section .rodata',
        '.balign 4',
        '.global gRestoredBankRemap',
        'gRestoredBankRemap:',
    ]
    for stock_sym, rest_sym in bank_pairs:
        out_lines.append(f'    .4byte {stock_sym}, {rest_sym}')
    out_lines += [
        '.global gRestoredBankRemapCount',
        'gRestoredBankRemapCount:',
        f'    .4byte {len(bank_pairs)}',
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    new_text = '\n'.join(out_lines) + '\n'
    if not args.output.exists() or args.output.read_text() != new_text:
        args.output.write_text(new_text)
    print(f'Generated dual-audio table: {len(bank_pairs)} bank pairs, {len(exported)} prefixed symbols')


if __name__ == '__main__':
    main()
