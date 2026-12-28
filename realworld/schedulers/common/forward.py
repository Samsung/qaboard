"""
Forwards connections between a TCP port of localhost and a unix socket. Two of them in a row let the containers use
the QA-Board server of this machine as http://localhost:<port>, without opening it to the network.
  forward.py unix <port> <socket>   listens on the socket, connects to the port
  forward.py tcp <port> <socket>    listens on the port, connects to the socket
"""
import asyncio
import os
import sys

listens_on, port, socket_path = sys.argv[1], int(sys.argv[2]), sys.argv[3]


async def pipe(reader, writer):
  try:
    while data := await reader.read(1 << 16):
      writer.write(data)
      await writer.drain()
    writer.write_eof()
  except (ConnectionError, OSError):
    writer.close()


async def handle(reader, writer):
  try:
    other_reader, other_writer = await (asyncio.open_unix_connection(socket_path) if listens_on == 'tcp'
                                        else asyncio.open_connection('127.0.0.1', port))
  except OSError:
    writer.close()
    return
  await asyncio.gather(pipe(reader, other_writer), pipe(other_reader, writer))
  other_writer.close()
  writer.close()


async def main():
  if listens_on == 'tcp':
    server = await asyncio.start_server(handle, '127.0.0.1', port)
  else:
    if os.path.exists(socket_path):
      os.unlink(socket_path)
    server = await asyncio.start_unix_server(handle, socket_path)
    os.chmod(socket_path, 0o666)
  async with server:
    await server.serve_forever()

asyncio.run(main())
