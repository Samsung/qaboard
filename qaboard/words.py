"""Words for people, in messages of `qa` and of the server"""


def plural(count: int, word: str, words: str | None = None) -> str:
  """1 run, 3 runs, 2 batches"""
  return f"{count} {word if count == 1 else (words or word + 's')}"


def plural_number(count: int, word: str, words: str | None = None) -> str:
  """The same for numbers that can be large: 12,345 runs"""
  return f"{count:,} {word if count == 1 else (words or word + 's')}"
