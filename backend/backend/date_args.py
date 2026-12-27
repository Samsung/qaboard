"""
The dates of ?from= and ?to=, for the endpoints that list runs and batches. Only the standard library: api.py imports it,
and must not import more of the server with it.
"""
import datetime


def date_arg(name, args, end=False):
  """
  ?from= or ?to=, as naive UTC like the database's dates: a day (its end for ?to=), or a date and time, in UTC unless it says.
  Browsers send the reader's midnight, with its offset.
  """
  value = (args.get(name) or '').strip()
  if not value:
    return None
  try:
    date = datetime.datetime.fromisoformat(value)
    if date.tzinfo is not None:
      date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return date + datetime.timedelta(days=1) if end and len(value) == len('2026-12-05') else date
  except (ValueError, OverflowError) as e:
    raise ValueError(f"{name}={value!r} isn't a date: use 2026-12-05 or 2026-12-05T10:00:00Z") from e
