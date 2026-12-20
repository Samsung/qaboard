"""
Checks of story.yaml that need more than a metric: hook(ctx, **args) -> (ok, message). See ../STORY.md#checks.
"""
import fnmatch
import re


# The files `qa check-bit-accuracy` lists as differing: "  ✗ out.png" on a terminal, "  FAILED out.png" otherwise
# (ui.symbol), "❌  out.png" from older versions
MISMATCH = re.compile(r'^\s*(?:❌|✗|FAILED)\s+(\S.*?)\s*$')


def differing_files(stdout: str) -> list[str]:
    return sorted({m.group(1) for line in stdout.splitlines() if (m := MISMATCH.match(line))})


def bit_accuracy(ctx, vs='parent', expect='same', only=None, batch='bitexact', platform='hw-model'):
    """
    Runs `qa check-bit-accuracy` on the check's commit against `vs` (`parent` or a commit id), and expects the outputs
    to be the `same` or to `differ`. With `only` (globs), the files that differ must all match one of them.
    """
    reference = ctx.parent(ctx.commit) if vs == 'parent' else vs
    result = ctx.qa('--platform', platform, 'check-bit-accuracy', '--batch', batch, '--reference', ctx.sha(reference))
    differing = differing_files(result.stdout)
    same = result.returncode == 0
    summary = f'{ctx.commit} vs {reference}: ' + ('bit-accurate' if same else f'{len(differing)} files differ: {", ".join(differing[:12])}')
    if expect == 'same':
        return same, summary
    if same:
        return False, summary
    if not differing:
        # not bit-accurate, but no file listed: qa's output changed, or the runs are missing
        return False, f'{summary}; qa listed no differing file:\n{result.stdout[-2000:]}'
    if only:
        unexpected = [f for f in differing if not any(fnmatch.fnmatch(f, pattern) for pattern in only)]
        if unexpected or not differing:
            return False, f'{summary}; not expected to differ: {", ".join(unexpected) or "(no file listed)"}'
    return True, summary
