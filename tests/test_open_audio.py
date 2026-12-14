import unittest

from services.open_audio import _map_archive_item


class MapArchiveItemTests(unittest.TestCase):
    def test_maps_open_audio_to_direct_stream_metadata(self) -> None:
        track = _map_archive_item(
            "open-release",
            {
                "metadata": {
                    "title": "Night Drive",
                    "creator": "Open Artist",
                    "licenseurl": "https://creativecommons.org/licenses/by/4.0/",
                },
                "files": [
                    {"name": "Night Drive.ogg", "length": "181.5"},
                    {"name": "cover.jpg"},
                ],
            },
        )

        self.assertIsNotNone(track)
        self.assertEqual(track["source"], "archive")
        self.assertEqual(track["audioUrl"], "https://archive.org/download/open-release/Night%20Drive.ogg")
        self.assertEqual(track["title"], "Night Drive")
        self.assertEqual(track["artist"], "Open Artist")
        self.assertEqual(track["duration"], 181.5)

    def test_rejects_non_open_licenses_and_items_without_audio(self) -> None:
        restricted = _map_archive_item(
            "restricted",
            {
                "metadata": {
                    "title": "Restricted",
                    "licenseurl": "https://creativecommons.org/licenses/by-nc/4.0/",
                },
                "files": [{"name": "track.mp3"}],
            },
        )
        no_audio = _map_archive_item(
            "no-audio",
            {
                "metadata": {
                    "title": "Image only",
                    "licenseurl": "https://creativecommons.org/licenses/by/4.0/",
                },
                "files": [{"name": "cover.jpg"}],
            },
        )
        private_audio = _map_archive_item(
            "private-audio",
            {
                "metadata": {
                    "title": "Private audio",
                    "licenseurl": "https://creativecommons.org/licenses/by/4.0/",
                },
                "files": [{"name": "track.mp3", "private": True}],
            },
        )

        self.assertIsNone(restricted)
        self.assertIsNone(no_audio)
        self.assertIsNone(private_audio)


if __name__ == "__main__":
    unittest.main()
