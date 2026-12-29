"""
Tests for qaboard/recordings.py and qaboard/events.py: what robots' recordings say. Their messages are made here, like
the recorders write them. Reading them needs `qaboard[recordings]`: without it, only events files are tested.
"""
import importlib.util
import json
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from qaboard import events, recordings
from qaboard.events import format_time
from qaboard.recordings import EventLog, RecordingError
from qaboard.upload import Uploader
from tests.test_upload_command import QaTestCase, ROOT

FIXTURES = Path(__file__).parent / 'fixtures'
S = 1_000_000_000
START = 1_700_000_000 * S
installed = unittest.skipUnless(all(importlib.util.find_spec(name) for name in ('mcap', 'mcap_protobuf', 'rosbags')), "needs qaboard[recordings]")

LOG, ROS1_LOG, DIAGNOSTICS, ODOMETRY = 'rcl_interfaces/msg/Log', 'rosgraph_msgs/msg/Log', 'diagnostic_msgs/msg/DiagnosticArray', 'nav_msgs/msg/Odometry'
# types that no store of messages knows
CUSTOM = {'my_robot/msg/Debug': "float32 cross_track_error\nmy_robot/Wheel[] wheels\n" + '=' * 80 + "\nMSG: my_robot/Wheel\nfloat64 speed\n"}


class Robot:
  """Writes a recording. `at` is in seconds since its start"""
  def __init__(self, path: Path, ros1=False):
    from mcap.writer import CompressionType, Writer
    from rosbags.typesys import Stores, get_types_from_msg, get_typestore
    self.path, self.ros1 = path, ros1
    self.store = get_typestore(Stores.ROS1_NOETIC if ros1 else Stores.ROS2_HUMBLE)
    for name, definition in CUSTOM.items():
      self.store.register(get_types_from_msg(definition, name))
    self.file = open(path, 'wb')
    self.writer = Writer(self.file, chunk_size=400, compression=CompressionType.ZSTD)
    self.writer.start()
    self.channels = {}

  def __enter__(self):
    return self

  def __exit__(self, *args):
    self.writer.finish()
    self.file.close()

  def channel(self, topic, type, encoding=None, definition=None, message_encoding=None):
    if topic not in self.channels:
      definition = definition if definition is not None else self.store.generate_msgdef(type, ros_version=1 if self.ros1 else 2)[0].encode()
      schema = self.writer.register_schema(type.replace('/msg/', '/') if self.ros1 else type, encoding or ('ros1msg' if self.ros1 else 'ros2msg'), definition)
      self.channels[topic] = self.writer.register_channel(topic, message_encoding or ('ros1' if self.ros1 else 'cdr'), schema)
    return self.channels[topic]

  def write(self, at, topic, data):
    time = START + round(at * S)
    self.writer.add_message(self.channels[topic], log_time=time, publish_time=time, data=data)

  def ros(self, at, topic, type, message, **channel):
    self.channel(topic, type, **channel)
    self.write(at, topic, bytes((self.store.serialize_ros1 if self.ros1 else self.store.serialize_cdr)(message, type)))

  def make(self, type, **fields):
    return self.store.types[type](**fields)

  def header(self):
    return self.make('std_msgs/msg/Header', stamp=self.make('builtin_interfaces/msg/Time', sec=1, nanosec=500_000_000), frame_id='map', **({'seq': 0} if self.ros1 else {}))

  def log(self, at, level, name, text, topic='/rosout'):
    if self.ros1:
      message = self.make(ROS1_LOG, header=self.header(), level=level, name=name, msg=text, file='', function='', line=0, topics=[])
    else:
      message = self.make(LOG, stamp=self.header().stamp, level=level, name=name, msg=text, file='', function='', line=0)
    self.ros(at, topic, ROS1_LOG if self.ros1 else LOG, message)

  def diagnostics(self, at, statuses, topic='/diagnostics'):
    status = 'diagnostic_msgs/msg/DiagnosticStatus'
    self.ros(at, topic, DIAGNOSTICS, self.make(DIAGNOSTICS, header=self.header(), status=[
      self.make(status, level=level, name=name, message=text, hardware_id='', values=[]) for name, (level, text) in statuses.items()]))

  def debug(self, at, error, wheels=(), **channel):
    self.ros(at, '/control/debug', 'my_robot/msg/Debug', self.make('my_robot/msg/Debug', cross_track_error=error, wheels=[self.make('my_robot/msg/Wheel', speed=speed) for speed in wheels]), **channel)

  def json(self, at, topic, type, message):
    self.channel(topic, type, encoding='jsonschema', definition=b'{}', message_encoding='json')
    self.write(at, topic, json.dumps(message).encode())


class Case(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def read(self, name='log.mcap', **options):
    return recordings.read_recording(self.folder / name, **options)


def brief(found):
  return [(event['time'], event['severity'], event['name'], event.get('text')) for event in found]


class TestEventsFile(Case):
  def test_the_readers_agree_on_the_fixtures(self):
    # the web app's reader is tested on the same: webapp/src/viewers/events/
    expected = json.loads((FIXTURES / 'events' / 'expected.json').read_text())
    for name, found in expected['events'].items():
      with self.subTest(name):
        self.assertEqual(events.parse_events((FIXTURES / 'events' / name).read_text()), found)

  def test_names(self):
    names = json.loads((FIXTURES / 'file-types.json').read_text())['events']
    self.assertEqual([name for name in names['yes'] if not events.is_events(name)], [])
    self.assertEqual([name for name in names['no'] if events.is_events(name)], [])

  def test_what_we_write_is_what_we_read(self):
    found = [{'time': 1.5, 'name': 'collision', 'severity': 'error', 'text': 'été "1"\nline 2', 'duration': 2.0, 'count': 3}, {'time': 2, 'name': 'docked', 'severity': 'info'}]
    recordings.write_events(self.folder / 'events.jsonl', found)
    self.assertEqual(events.parse_events((self.folder / 'events.jsonl').read_text(encoding='utf-8')), found)
    recordings.write_events(self.folder / 'events.jsonl', [])
    self.assertEqual(events.parse_events((self.folder / 'events.jsonl').read_text()), [])
    with self.assertRaises(ValueError):
      recordings.write_events(self.folder / 'my-events.json', found)

  def test_metrics_of_the_names_asked_have_their_zeros(self):
    found = [{'time': 1, 'name': 'collision', 'severity': 'error', 'count': 4}, {'time': 2, 'name': 'collision', 'severity': 'info'}]
    metrics = recordings.events_metrics(found, ['collision', 'disengagement'])
    self.assertEqual({key: float(value) for key, value in metrics.items()}, {'events/errors': 1, 'events/warnings': 0, 'events/collision': 2, 'events/disengagement': 0})
    self.assertTrue(all(metric.definition['smaller_is_better'] and metric.definition['aggregation'] == 'sum' for metric in metrics.values()))

  def test_a_file_keeps_the_errors_and_says_what_it_left_out(self):
    found = [{'time': i, 'name': 'node', 'severity': 'error' if i % 100 == 99 else 'warning'} for i in range(3000)]
    kept = recordings.kept_events(found)
    self.assertEqual(sum(event['severity'] == 'error' for event in kept), 30)
    self.assertEqual(len(kept), recordings.MAX_EVENTS + 1)
    self.assertEqual([event['time'] for event in kept], sorted(event['time'] for event in kept))
    self.assertEqual((kept[-1]['severity'], kept[-1]['text']), ('info', '1,000 of its 3,000 events are listed, errors first'))
    self.assertEqual(recordings.kept_events(found[:1000]), found[:1000])

  def test_clock(self):
    self.assertEqual([format_time(t) for t in (0, 12.44, 59.96, 3600 + 125.5)], ['00:00.0', '00:12.4', '01:00.0', '1:02:05.5'])


class TestEventLog(unittest.TestCase):
  def test_the_same_message_is_one_event_whatever_its_numbers(self):
    log = EventLog()
    for i in range(10):
      log.add(i * S, 'controller', 'warning', f"Current loop rate is {i}.93 Hz")
    log.add(3 * S, 'controller', 'error', "Failed to make progress")
    log.add(60 * S, 'controller', 'warning', "Current loop rate is 7.2 Hz")
    self.assertEqual(log.events(0), [
      {'time': 0.0, 'name': 'controller', 'severity': 'warning', 'text': 'Current loop rate is 0.93 Hz', 'duration': 9.0, 'count': 10},
      {'time': 3.0, 'name': 'controller', 'severity': 'error', 'text': 'Failed to make progress'},
      {'time': 60.0, 'name': 'controller', 'severity': 'warning', 'text': 'Current loop rate is 7.2 Hz'},
    ])

  def test_words_are_not_numbers(self):
    log = EventLog()
    log.add(0, 'a', 'error', 'dead end')
    log.add(1, 'a', 'error', 'face lost')
    log.add(2, 'a', 'error', 'id 7ebb2fa1626b')
    log.add(3, 'a', 'error', 'id 8fcc3ab2737c')
    self.assertEqual([event.get('count', 1) for event in log.events(0)], [1, 1, 2])

  def test_a_diagnostic_lasts_until_it_changes(self):
    log = EventLog()
    for i in range(30):
      log.diagnostic(i * S, 'gps', None if i < 5 or i > 20 else 'warning', '' if i < 5 or i > 20 else 'No fix')
      log.diagnostic(i * S, 'motors', 'error' if i > 25 else None, 'too hot')
    self.assertEqual(log.events(0), [
      {'time': 5.0, 'name': 'gps', 'severity': 'warning', 'text': 'No fix', 'duration': 16.0},
      {'time': 26.0, 'name': 'motors', 'severity': 'error', 'text': 'too hot', 'duration': 3.0},
    ])


@installed
class TestReading(Case):
  def drive(self, name='log.mcap', seconds=20, **options):
    with Robot(self.folder / name, **options) as robot:
      for i in range(seconds):
        robot.log(i, 2 if robot.ros1 else 20, '/planner', f"step {i}")
        robot.debug(i, i / 10 - 1, wheels=[i, 2 * i] if i else [])
      levels = {'warn': 4, 'error': 8, 'fatal': 16} if robot.ros1 else {'warn': 30, 'error': 40, 'fatal': 50}
      robot.log(seconds, levels['warn'], '/planner', 'replanning')
      robot.log(seconds + 1, levels['error'], '/planner', 'no path found')
      robot.log(seconds + 2, levels['fatal'], '/base', 'motor fault')

  def test_the_log_of_ros_1_and_2(self):
    for ros1 in (False, True):
      with self.subTest(ros1=ros1):
        self.drive(ros1=ros1)
        recording = self.read(topics={'error': {'topic': '/control/debug.cross_track_error', 'metrics': ['min', 'max', 'mean', 'last', 'p50', {'time_over': 0.5}]},
                                      'wheel': '/control/debug.wheels[1].speed', 'stamp': '/rosout.header.stamp' if ros1 else '/rosout.stamp'})
        self.assertEqual(brief(recording.events), [(20.0, 'warning', 'planner', 'replanning'), (21.0, 'error', 'planner', 'no path found'), (22.0, 'error', 'base', 'motor fault')])
        self.assertEqual((recording.sources, recording.duration, recording.warnings, recording.is_cut), (['/rosout'], 22.0, [], False))
        metrics = {key: round(float(value), 3) for key, value in recording.metrics.items()}
        self.assertEqual(metrics, {'events/errors': 2, 'events/warnings': 1, 'error/min': -1, 'error/max': 0.9, 'error/mean': -0.05, 'error/last': 0.9, 'error/p50': -0.05, 'error/time over 0.5': 3})
        times, values = recording.values('wheel')
        # an empty list has no first element: no value then
        self.assertEqual((times[:3].tolist(), values[1:3].tolist(), str(values[0])), ([0.0, 1.0, 2.0], [2.0, 4.0], 'nan'))
        self.assertEqual(recording.values('stamp')[1][0], 1.5)

  def test_metrics_of_the_absolute_value(self):
    self.drive()
    recording = self.read(topics={'error': {'topic': '/control/debug.cross_track_error', 'metrics': ['max', 'rms'], 'abs': True}})
    self.assertEqual(round(float(recording.metrics['error/max']), 3), 1)
    self.assertEqual(round(float(recording.values('error')[1].min()), 3), -1)

  def test_diagnostics(self):
    with Robot(self.folder / 'log.mcap') as robot:
      for i in range(10):
        # ROS 2's levels are bytes. 3 is STALE
        robot.diagnostics(i, {'gps: fix': (1 if i < 4 else 0, 'No RTK fix' if i < 4 else 'OK'), 'lidar': (0, ''), 'imu': (3 if i > 7 else 0, 'timeout')})
        robot.diagnostics(i, {'/Sensors/gps': (1, 'No RTK fix')}, topic='/diagnostics_agg')
    recording = self.read()
    self.assertEqual(recording.events, [
      {'time': 0.0, 'name': 'gps: fix', 'severity': 'warning', 'text': 'No RTK fix', 'duration': 4.0},
      {'time': 8.0, 'name': 'imu', 'severity': 'error', 'text': 'timeout', 'duration': 1.0},
    ])
    # /diagnostics_agg repeats /diagnostics
    self.assertEqual(recording.sources, ['/diagnostics'])

  def test_foxglove_events_and_logs_in_json(self):
    with Robot(self.folder / 'log.mcap') as robot:
      start = START // S
      event = lambda at, end, **metadata: {'start_time': {'sec': start + at, 'nsec': 0}, 'end_time': {'sec': start + end, 'nsec': 0}, 'metadata': [{'key': k, 'value': v} for k, v in metadata.items()]}
      robot.json(0, '/log', 'foxglove.Log', {'timestamp': {'sec': 0, 'nsec': 0}, 'level': 2, 'name': 'nav', 'message': 'starting'})
      robot.json(1, '/log', 'foxglove.Log', {'timestamp': {'sec': 0, 'nsec': 0}, 'level': 5, 'name': 'nav', 'message': 'lost'})
      robot.json(2, '/events', 'foxglove.Event', event(2, 2, name='collision', severity='critical', text='with pallet_3'))
      robot.json(9, '/events', 'foxglove.Event', event(4, 9, type='disengagement', zone='dock 3'))
    self.assertEqual(self.read().events, [
      {'time': 1.0, 'name': 'nav', 'severity': 'error', 'text': 'lost'},
      {'time': 2.0, 'name': 'collision', 'severity': 'error', 'text': 'with pallet_3'},
      # logged when it ended
      {'time': 4.0, 'name': 'disengagement', 'severity': 'info', 'text': 'zone: dock 3', 'duration': 5.0},
    ])

  def test_protobuf(self):
    from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
    file = descriptor_pb2.FileDescriptorProto(name='foxglove/Log.proto', package='foxglove', syntax='proto3')
    log = file.message_type.add(name='Log')
    for number, (name, type) in enumerate({'level': descriptor_pb2.FieldDescriptorProto.TYPE_INT32, 'message': descriptor_pb2.FieldDescriptorProto.TYPE_STRING, 'name': descriptor_pb2.FieldDescriptorProto.TYPE_STRING}.items(), start=2):
      log.field.add(name=name, number=number, type=type, label=descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL)
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    Log = message_factory.GetMessageClass(pool.FindMessageTypeByName('foxglove.Log'))
    with Robot(self.folder / 'log.mcap') as robot:
      robot.channel('/log', 'foxglove.Log', encoding='protobuf', definition=descriptor_pb2.FileDescriptorSet(file=[file]).SerializeToString(), message_encoding='protobuf')
      robot.write(0, '/log', Log(level=1, name='nav', message='starting').SerializeToString())
      robot.write(3, '/log', Log(level=4, name='nav', message='lost').SerializeToString())
    recording = self.read(topics={'level': '/log.level', 'typo': '/log.levl'})
    self.assertEqual(brief(recording.events), [(3.0, 'error', 'nav', 'lost')])
    self.assertEqual(recording.values('level')[1].tolist(), [1, 4])
    self.assertEqual(recording.warnings, ['typo: /log.levl: no levl in its messages, but level, message, name'])

  def test_a_recording_without_a_log_measured_nothing(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.debug(0, 1.0)
    recording = self.read(events=['collision'])
    self.assertEqual((recording.sources, recording.events, recording.metrics), ([], [], {}))
    with Robot(self.folder / 'quiet.mcap') as robot:
      robot.log(0, 20, 'planner', 'fine')
    self.assertEqual({key: float(value) for key, value in self.read('quiet.mcap', events=['collision']).metrics.items()}, {'events/errors': 0, 'events/warnings': 0, 'events/collision': 0})

  def test_topics_that_are_not_there(self):
    self.drive()
    recording = self.read(topics={'a': '/control/debg.cross_track_error', 'b': {'topic': '/control/debug.cross', 'metrics': ['max']}, 'c': '/control/debug.wheels', 'd': '/control/debug'})
    self.assertEqual(recording.warnings, [
      'a: no topic /control/debg in log.mcap. Did you mean /control/debug?',
      'b: /control/debug.cross: no cross in its messages, but cross_track_error, wheels',
      "c: /control/debug.wheels isn't a number, but list",
      "d: /control/debug isn't a number: add one of its fields, cross_track_error, wheels",
    ])
    self.assertEqual(sorted(recording.metrics), ['events/errors', 'events/warnings'])

  def test_what_is_wrong_in_the_configuration(self):
    for topics, why in (
      ({'a': {'topic': '/a.b', 'metrics': ['p950']}}, 'a: unknown metric "p950". There are min, max, mean, rms, last, p95'),
      ({'a': {'metrics': ['max']}}, 'a: give a topic and its field'),
      (['/a.b'], 'give a name to each'),
    ):
      with self.subTest(why), self.assertRaises(RecordingError) as raised:
        recordings.as_topics(topics)
      self.assertIn(why, str(raised.exception))

  def test_a_file_cut_by_a_crash(self):
    self.drive(seconds=60)
    whole = (self.folder / 'log.mcap').read_bytes()
    (self.folder / 'cut.mcap').write_bytes(whole[:len(whole) // 2])
    recording = self.read('cut.mcap', topics={'error': '/control/debug.cross_track_error'})
    self.assertTrue(recording.is_cut)
    self.assertTrue(10 < recording.duration < 60)
    # each second has a log message, then this topic's
    self.assertIn(len(recording.values('error')[0]) - int(recording.duration), (0, 1))
    self.assertEqual([(event['time'], event['severity'], event['name']) for event in recording.events], [(recording.duration, 'info', 'recording')])
    self.assertEqual(float(recording.metrics['events/errors']), 0)
    self.assertEqual(recording.warnings, [f"cut.mcap is damaged or cut short: read until {format_time(recording.duration)}"])

  def test_a_file_damaged_in_its_middle(self):
    self.drive(seconds=60)
    whole = bytearray((self.folder / 'log.mcap').read_bytes())
    middle = len(whole) // 3
    whole[middle:middle + 200] = b'\xff' * 200
    (self.folder / 'log.mcap').write_bytes(whole)
    recording = self.read()
    self.assertTrue(recording.is_cut)
    # the index at its end says how long it was, and we only say what we read
    self.assertTrue(5 < recording.duration < 60, recording.duration)

  def test_a_clock_that_jumps(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.log(-1_600_000_000, 40, 'clock', 'not set')
      robot.log(0, 40, 'clock', 'set')
    self.assertIn('its clock was set while it recorded', self.read().warnings[0])

  def test_one_bad_message_does_not_lose_the_others(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.log(0, 40, 'a', 'first')
      robot.write(1, '/rosout', b'\0\1\0\0\xff')
      robot.log(2, 40, 'a', 'third')
    recording = self.read()
    self.assertEqual([event['text'] for event in recording.events], ['first', 'third'])
    self.assertIn("/rosout in log.mcap: some of its messages can't be read", recording.warnings[0])

  def test_a_log_that_cannot_be_read_is_not_a_count_of_0(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.debug(0, 1.0)
      robot.channel('/rosout', LOG, message_encoding='flatbuffer')
      robot.write(1, '/rosout', b'?')
    recording = self.read()
    self.assertEqual((recording.sources, recording.metrics), ([], {}))
    self.assertEqual(recording.warnings, ["/rosout in log.mcap: its messages can't be read (flatbuffer)"])

  def test_types_that_the_file_does_not_define(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.channel('/rosout', LOG, definition=b'')
      robot.log(0, 40, 'a', 'known by everyone')
      robot.debug(1, 1.0, definition=b'')
    recording = self.read(topics={'error': '/control/debug.cross_track_error'})
    self.assertEqual(len(recording.events), 1)
    self.assertEqual(recording.warnings, ["/control/debug in log.mcap: the recording doesn't have the definition of my_robot/msg/Debug"])

  def test_not_a_recording(self):
    for content in (b'', b'hello', b'\x89MCAP0\r\n'):
      (self.folder / 'log.mcap').write_bytes(content)
      with self.subTest(content):
        if content.startswith(b'\x89MCAP'):
          self.assertEqual((self.read().metrics, self.read().is_cut), ({}, True))
        else:
          with self.assertRaisesRegex(RecordingError, "log.mcap isn't an MCAP file"):
            self.read()

  def test_series_are_plotted_by_time(self):
    self.drive()
    recording = self.read(topics={'error': '/control/debug.cross_track_error'})
    path = recordings.write_series(recording, self.folder, 'log')
    self.assertEqual(path, self.folder / 'log.series.json')
    series = json.loads(path.read_text())['series']['error']
    self.assertEqual((series['axis'], series['x'][:3], series['time'][:3]), ('time', [0, 1, 2], [0, 1, 2]))


def write_bag(path):
  """A ROS 1 .bag or a ROS 2 .db3, with a log and a custom type"""
  from rosbags.rosbag1 import Writer as Bag
  from rosbags.rosbag2 import StoragePlugin, Writer as Folder
  with Robot(path.parent / 'unused.mcap', ros1=path.suffix == '.bag') as robot:
    log = robot.make(ROS1_LOG, header=robot.header(), level=8, name='/planner', msg='no path', file='', function='', line=0, topics=[]) if robot.ros1 else \
          robot.make(LOG, stamp=robot.header().stamp, level=40, name='planner', msg='no path', file='', function='', line=0)
    debug = robot.make('my_robot/msg/Debug', cross_track_error=2.0, wheels=[])
    messages = [('/rosout', ROS1_LOG if robot.ros1 else LOG, log), ('/control/debug', 'my_robot/msg/Debug', debug)]
    with (Bag(path) if robot.ros1 else Folder(path.parent / 'bag', version=9, storage_plugin=StoragePlugin.SQLITE3)) as writer:
      for topic, type, message in messages:
        connection = writer.add_connection(topic, type, typestore=robot.store)
        writer.write(connection, START, robot.store.serialize_ros1(message, type) if robot.ros1 else robot.store.serialize_cdr(message, type))
  if path.suffix != '.bag':
    (path.parent / 'bag' / 'bag.db3').rename(path)


def forget_types(path):
  """Makes a .db3 like the old ones, that don't have the definitions of their messages"""
  import sqlite3
  with sqlite3.connect(path) as db:
    db.execute('DROP TABLE IF EXISTS message_definitions')
    db.execute('UPDATE schema SET schema_version = 3')
  db.close()


@installed
class TestConversion(Case):
  def test_bags(self):
    for name in ('log.bag', 'log.db3'):
      with self.subTest(name):
        write_bag(self.folder / name)
        recording = self.read(name, topics={'error': '/control/debug.cross_track_error'})
        self.assertEqual(brief(recording.events), [(0.0, 'error', 'planner', 'no path')])
        self.assertEqual((recording.values('error')[1].tolist(), recording.warnings, recording.path), ([2.0], [], self.folder / name))

  def test_an_old_db3_without_its_types(self):
    write_bag(self.folder / 'log.db3')
    forget_types(self.folder / 'log.db3')
    recording = self.read('log.db3')
    self.assertEqual(len(recording.events), 1)
    self.assertIn('left out: /control/debug', recording.warnings[0])

  def test_a_broken_bag(self):
    (self.folder / 'log.bag').write_bytes(b'#ROSBAG V2.0\n' + b'?' * 100)
    with self.assertRaises(RecordingError):
      self.read('log.bag')


class TestQaUpload(QaTestCase):
  def qa(self, *args, **env):
    return super().qa(*args, **{'NO_COLOR': '1', **env})

  def without_mcap(self):
    missing = self.work / 'missing'
    missing.mkdir()
    (missing / 'mcap.py').write_text("raise ImportError('No module named mcap')")
    return missing

  @installed
  def test_a_recording(self):
    with Robot(self.work / 'log.mcap') as robot:
      robot.log(0, 20, 'planner', 'starting')
      for i in range(3):
        robot.log(12.4 + 20 * i, 40, 'planner', 'no path found')
    server = self.server()
    result = self.qa('upload', 'log.mcap', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("log.mcap: 3 errors, 0 warnings in 00:52.4 (/rosout)\n", result.stderr)
    self.assertIn("  00:12.4  planner: no path found (×3)\n", result.stderr)
    self.assertEqual([event['time'] for event in events.parse_events(server.files['log.events.jsonl'].decode())], [12.4, 32.4, 52.4])
    self.assertIn('log.mcap', server.files)
    self.assertIn('no path found', server.files['log.txt'].decode())
    finished = server.outputs()[-1]
    self.assertEqual({key: value for key, value in finished['metrics'].items() if key.startswith('events/')}, {'events/errors': 3, 'events/warnings': 0})
    self.assertEqual(finished['metrics_definitions']['events/errors'], {'label': 'Error events', 'short_label': 'Errors', 'smaller_is_better': True, 'aggregation': 'sum'})

    server = self.server()
    self.assertEqual(self.qa('upload', '--no-read', 'log.mcap', server=server).returncode, 0)
    self.assertNotIn('log.events.jsonl', server.files)
    self.assertNotIn('events/errors', server.outputs()[-1]['metrics'])

  @installed
  def test_a_projects_topics(self):
    (self.work / 'qaboard.yaml').write_text(textwrap.dedent('''
      project: {name: kitefin/planner}
      outputs:
        recordings:
          events: [collision]
          topics:
            error: {topic: /control/debug.cross_track_error, metrics: [max]}
            speed: /odom.twist.twist.linear.x
    '''))
    with Robot(self.work / 'log.mcap') as robot:
      robot.log(0, 20, 'planner', 'starting')
      robot.debug(1, 0.5)
    server = self.server()
    result = self.qa('upload', 'log.mcap', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("warning: speed: no topic /odom in log.mcap", result.stderr)
    self.assertIn("warning: speed: no topic /odom in log.mcap", server.files['log.txt'].decode())
    metrics = server.outputs()[-1]['metrics']
    self.assertEqual({key: metrics.get(key) for key in ('events/collision', 'error/max', 'speed/max')}, {'events/collision': 0, 'error/max': 0.5, 'speed/max': None})
    self.assertEqual(list(json.loads(server.files['log.series.json'])['series']), ['error'])

  @installed
  def test_a_bag_is_saved_as_mcap(self):
    write_bag(self.work / 'log.db3')
    server = self.server()
    result = self.qa('upload', 'log.db3', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual({name for name in server.files if name.startswith('log.') and name != 'log.txt'}, {'log.mcap', 'log.events.jsonl'})

    # the MCAP misses some topics: the original has them
    forget_types(self.work / 'log.db3')
    server = self.server()
    result = self.qa('upload', 'log.db3', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('left out: /control/debug', result.stderr)
    self.assertIn("log.db3 is saved too: it has what the MCAP doesn't", server.files['log.txt'].decode())
    self.assertEqual(server.files['log.db3'], (self.work / 'log.db3').read_bytes())
    self.assertIn('log.mcap', server.files)

  def test_without_the_optional_install(self):
    (self.work / 'log.mcap').write_bytes(b'\x89MCAP0\r\n')
    server = self.server()
    result = self.qa('upload', 'log.mcap', server=server, PYTHONPATH=f"{self.without_mcap()}:{ROOT}")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(result.stderr.count('pip install "qaboard[recordings]"'), 1, result.stderr)
    self.assertIn('log.mcap', server.files)
    self.assertNotIn('events/errors', server.outputs()[-1]['metrics'])

  def test_an_events_file_needs_no_install(self):
    (self.work / 'events.jsonl').write_text('{"time": 12.4, "name": "collision", "severity": "error"}\n{"time": 20, "name": "docked"}\n')
    server = self.server()
    result = self.qa('upload', 'events.jsonl', server=server, PYTHONPATH=f"{self.without_mcap()}:{ROOT}")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('events.jsonl: 1 error, 0 warnings, 1 other event\n', result.stderr)
    metrics = server.outputs()[-1]['metrics']
    self.assertEqual((metrics['events/errors'], metrics['events/warnings']), (1, 0))

  def test_a_file_that_is_not_ours(self):
    (self.work / 'events.jsonl').write_text('{"user": 3}\n')
    server = self.server()
    result = self.qa('upload', 'events.jsonl', server=server)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn('events.jsonl has no event that we can read', result.stderr)
    self.assertNotIn('events/errors', server.outputs()[-1]['metrics'])


class TestReadingARunsFiles(Case):
  def read_files(self, *names, **options):
    out = self.folder / 'out'
    out.mkdir(exist_ok=True)
    return recordings.read_recordings({name: self.folder / name for name in names}, out, **options)

  @installed
  def test_the_users_events_win_over_the_recordings(self):
    with Robot(self.folder / 'log.mcap') as robot:
      robot.log(0, 40, 'planner', 'no path')
    (self.folder / 'log.events.jsonl').write_text('{"time": 1, "name": "collision", "severity": "warning"}\n')
    read = self.read_files('log.mcap', 'log.events.jsonl')
    self.assertEqual(sorted(read.files), ['log.events.jsonl', 'log.mcap'])
    self.assertEqual({key: float(value) for key, value in read.metrics.items()}, {'events/errors': 0, 'events/warnings': 1})

  @installed
  def test_several_recordings_are_counted_together(self):
    for name in ('a.mcap', 'b.mcap'):
      with Robot(self.folder / name) as robot:
        robot.log(0, 40, 'planner', 'no path')
        robot.debug(0, 1.0 if name == 'a.mcap' else 3.0)
    config = {'topics': {'error': {'topic': '/control/debug.cross_track_error', 'metrics': ['max', 'mean']}}}
    read = self.read_files('a.mcap', 'b.mcap', config=config)
    self.assertEqual({key: float(value) for key, value in read.metrics.items()}, {'events/errors': 2, 'events/warnings': 0, 'error/max': 3, 'error/mean': 2})
    self.assertEqual(sorted(read.files), ['a.events.jsonl', 'a.mcap', 'a.series.json', 'b.events.jsonl', 'b.mcap', 'b.series.json'])

  @installed
  def test_a_topic_that_one_of_them_has(self):
    # e.g. the log in a recording, the sensors in another
    with Robot(self.folder / 'log.mcap') as robot:
      robot.log(0, 20, 'planner', 'fine')
    with Robot(self.folder / 'sensors.mcap') as robot:
      robot.debug(0, 1.0)
    read = self.read_files('log.mcap', 'sensors.mcap', config={'topics': {'error': '/control/debug.cross_track_error', 'typo': '/control/debug.cross', 'speed': '/odom.x'}})
    self.assertEqual([line for line in read.said if 'warning: ' in line], [
      'warning: typo: /control/debug.cross: no cross in its messages, but cross_track_error, wheels', 'warning: speed: no topic /odom in log.mcap'])

  def test_a_wrong_configuration_is_said_and_loses_nothing(self):
    (self.folder / 'events.jsonl').write_text('{"time": 1, "name": "collision", "severity": "error"}\n')
    read = self.read_files('events.jsonl', config={'topics': ['/odom']})
    self.assertIn('warning: qaboard.yaml: outputs.recordings.topics: give a name to each', read.said[0])
    self.assertEqual(float(read.metrics['events/errors']), 1)

  @installed
  def test_a_bag_is_kept_when_its_mcap_cannot_be_read(self):
    write_bag(self.folder / 'log.bag')
    with mock.patch.object(recordings, 'read_recording', side_effect=RecordingError('cut')):
      self.assertIn('log.bag', self.read_files('log.bag').files)

  def test_false_reads_nothing(self):
    self.assertEqual(self.read_files('log.mcap', config=False).metrics, {})


class TestQaRun(QaTestCase):
  """`qa run` reads the recordings of a run when qaboard.yaml has outputs.recordings"""
  def run_project(self, config, code):
    (self.work / 'qaboard.yaml').write_text(f"project: {{name: kitefin/planner, entrypoint: main.py}}\ninputs: {{database: /}}\noutputs: {config}\n")
    (self.work / 'main.py').write_text(textwrap.dedent(code))
    result = self.qa('--offline', 'run', '--input-path', str(self.work / 'junit.xml'), ci=False)
    metrics = next(self.work.rglob('metrics.json'))
    return result, json.loads(metrics.read_text()), metrics.parent

  CODE = '''
    def run(ctx):
      (ctx.output_dir / 'events.jsonl').write_text('{"time": 1, "name": "collision", "severity": "error"}')
      return {"is_failed": False, "events/warnings": 7}
  '''

  def test_events(self):
    result, metrics, _ = self.run_project('{recordings: {events: [collision]}}', self.CODE)
    # what run() returns wins
    self.assertEqual({key: metrics.get(key) for key in ('events/errors', 'events/collision', 'events/warnings')}, {'events/errors': 1, 'events/collision': 1, 'events/warnings': 7}, result.stderr)

  def test_only_when_asked(self):
    _, metrics, _ = self.run_project('{}', self.CODE)
    self.assertNotIn('events/errors', metrics)

  @installed
  def test_a_recording(self):
    result, metrics, folder = self.run_project('{recordings: true}', f'''
      import sys
      sys.path.insert(0, {str(ROOT)!r})
      def run(ctx):
        from tests.test_recordings import Robot
        with Robot(ctx.output_dir / 'log.mcap') as robot:
          robot.log(0, 40, 'planner', 'no path')
        return {{"is_failed": False}}
    ''')
    self.assertEqual(metrics.get('events/errors'), 1, result.stderr)
    self.assertTrue((folder / 'log.events.jsonl').exists())

  def run_a_bag(self, name='log.bag', outputs='{recordings: true}', storage='', code=''):
    """A run that writes a bag. Returns its server, folder, log and the files of its manifest"""
    write_bag(self.work / name)
    if code == 'old':
      forget_types(self.work / name)
    (self.work / 'qaboard.yaml').write_text(f"project: {{name: kitefin/planner, entrypoint: main.py}}\n{storage}\ninputs: {{database: /}}\noutputs: {outputs}\n")
    # a link to the input, like some projects make
    (self.work / 'main.py').write_text(f"def run(ctx):\n  (ctx.output_dir / '{name}').symlink_to(ctx.input_path)\n  return {{'is_failed': False}}\n" if code == 'link' else
                                       f"import shutil\ndef run(ctx):\n  shutil.copy(ctx.input_path, ctx.output_dir / '{name}')\n  return {{'is_failed': False}}\n")
    server = self.server()
    result = self.qa('run', '--input-path', str(self.work / name), server=server, NO_COLOR='1')
    self.assertEqual(result.returncode, 0, result.stderr)
    folder = next(self.work.parent.rglob('manifest.outputs.json')).parent
    self.assertTrue((folder / name).exists())  # we never delete it
    self.assertTrue((self.work / name).exists())
    return server, folder, (folder / 'log.txt').read_text(), json.loads((folder / 'manifest.outputs.json').read_text())

  @installed
  def test_a_bag_is_not_sent_when_its_mcap_has_it_all(self):
    server, folder, log, manifest = self.run_a_bag()
    self.assertIn('log.mcap', server.files)
    self.assertNotIn('log.bag', server.files)
    self.assertIn('log.mcap', manifest)
    self.assertNotIn('log.bag', manifest)
    self.assertIn("log.bag isn't sent to QA-Board: its MCAP has all its messages", log)
    self.assertIn("log.bag isn't sent", server.files['log.txt'].decode())
    self.assertEqual([name for name in server.files if name.startswith('.qaboard/')], [])
    # what `qa sync` would send later: the same, unless the bag isn't the one we converted anymore
    self.assertNotIn('log.bag', dict(Uploader('', 1, folder)._files(final=True)))
    with (folder / 'log.bag').open('ab') as f:
      f.write(b'more')
    self.assertIn('log.bag', dict(Uploader('', 1, folder)._files(final=True)))

  @installed
  def test_a_link_to_a_bag(self):
    server, folder, log, _ = self.run_a_bag(code='link')
    self.assertTrue((folder / 'log.bag').is_symlink())
    self.assertIn('log.mcap', server.files)
    self.assertNotIn('Not sending links', log)

  @installed
  def test_a_bag_is_sent_when_its_mcap_misses_topics(self):
    server, _, log, manifest = self.run_a_bag('log.db3', code='old')
    self.assertLessEqual({'log.db3', 'log.mcap'}, set(server.files))
    self.assertLessEqual({'log.db3', 'log.mcap'}, set(manifest))
    self.assertIn("log.db3 is saved too: it has what the MCAP doesn't", log)

  @installed
  def test_a_bag_is_sent_when_outputs_live_asks_for_it(self):
    server, _, log, manifest = self.run_a_bag(outputs='{recordings: true, live: "*.bag"}')
    self.assertIn('log.bag', server.files)
    self.assertIn('log.bag', manifest)
    self.assertIn('log.bag is saved too', log)

  @installed
  def test_a_shared_storage_has_both(self):
    server, _, log, manifest = self.run_a_bag(storage=f"storage: {self.work.parent / 'shared'}")
    self.assertEqual(server.files, {})
    self.assertLessEqual({'log.bag', 'log.mcap'}, set(manifest))
    self.assertIn("log.bag is saved too, next to its MCAP. To save only the MCAP, write the bag outside the run's folder", log)


if __name__ == '__main__':
  unittest.main()
