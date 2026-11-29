import asyncio
import unittest

from agent_kit.isolation import reachable, wait_until_isolated


class IsolationTest(unittest.IsolatedAsyncioTestCase):
    async def test_unreachable_destination_passes_at_once(self):
        waited = await wait_until_isolated("127.0.0.1:9", timeout=2)  # discard port: nothing listens
        self.assertLess(waited, 1.5)

    async def test_reachable_destination_refuses_to_run(self):
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        self.assertTrue(await reachable("127.0.0.1", port))
        with self.assertRaisesRegex(RuntimeError, "refusing to run"):
            await wait_until_isolated(f"127.0.0.1:{port}", timeout=1.5)
        server.close()


if __name__ == "__main__":
    unittest.main()
