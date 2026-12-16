import os
import unittest
from unittest.mock import patch

from database.supabase_client import get_supabase_admin_client, get_supabase_client


class SupabaseClientTests(unittest.TestCase):
    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://school-project.supabase.co",
            "SUPABASE_KEY": "public-key",
        },
        clear=True,
    )
    @patch("database.supabase_client.create_client")
    def test_public_client_uses_environment_configuration(self, create_client):
        create_client.return_value = object()

        client, error = get_supabase_client()

        self.assertIsNotNone(client)
        self.assertIsNone(error)
        create_client.assert_called_once_with(
            "https://school-project.supabase.co",
            "public-key",
        )

    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://school-project.supabase.co",
            "SUPABASE_KEY": "public-key",
            "SUPABASE_SERVICE_ROLE_KEY": "server-only-key",
        },
        clear=True,
    )
    @patch("database.supabase_client.create_client")
    def test_admin_client_uses_server_role_key(self, create_client):
        create_client.return_value = object()

        client, error = get_supabase_admin_client()

        self.assertIsNotNone(client)
        self.assertIsNone(error)
        create_client.assert_called_once_with(
            "https://school-project.supabase.co",
            "server-only-key",
        )


if __name__ == "__main__":
    unittest.main()
