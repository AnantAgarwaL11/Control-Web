import asyncio
import unittest

from app import main


class HealthEndpointTests(unittest.TestCase):
    def test_health_includes_service_identity(self):
        result = asyncio.run(main.health())
        self.assertEqual(result["service"], "webcontrol-backend")

    def test_health_still_reports_status_ok(self):
        result = asyncio.run(main.health())
        self.assertEqual(result["status"], "ok")
