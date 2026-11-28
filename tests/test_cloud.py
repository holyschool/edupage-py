import tempfile
import unittest
from pathlib import Path

from edupage_api.cloud import Cloud, EduCloudFile


class FakeResponse:
    def __init__(self, data=None, text="", content=b"", status_code=200, url=""):
        self._data = data
        self.text = text
        self.content = content
        self.status_code = status_code
        self.url = url

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.get_calls = []

    def post(self, url, data=None, files=None, **kwargs):
        self.calls.append({"url": url, "data": data, "files": files})
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        self.get_calls.append({"url": url, "kwargs": kwargs})
        return self.responses.pop(0)


class FakeEdupage:
    def __init__(self, session):
        self.subdomain = "example"
        self.session = session
        self.is_logged_in = True
        self.gsec_hash = "hash"


class CloudTests(unittest.TestCase):
    def test_list_files_reads_cloud_file_list(self):
        response = FakeResponse(
            data={
                "r": {
                    "files": [
                        {
                            "id": "abc123",
                            "name": "report.pdf",
                            "path": "/files/report.pdf",
                            "size": "2048",
                        }
                    ]
                }
            }
        )
        session = FakeSession(response)

        files = Cloud(FakeEdupage(session)).list_files()

        self.assertEqual(len(files), 1)
        cloud_file = files[0]
        self.assertEqual(cloud_file.cloud_id, "abc123")
        self.assertEqual(cloud_file.name, "report.pdf")
        self.assertEqual(cloud_file.size, 2048)
        self.assertEqual(cloud_file.remote_id, "abc123")
        self.assertEqual(
            cloud_file.get_url(FakeEdupage(session)),
            "https://example.edupage.org/files/report.pdf",
        )
        self.assertEqual(
            session.calls[0],
            {
                "url": "https://example.edupage.org/timeline/server/cloud.js?__func=cloudFileList",
                "data": {"__gsh": "hash"},
                "files": None,
            },
        )

    def test_list_files_accepts_top_level_files(self):
        response = FakeResponse(
            data={"files": [{"id": "1", "name": "a.txt", "path": "/files/a.txt"}]}
        )
        session = FakeSession(response)

        files = Cloud(FakeEdupage(session)).list_files()

        self.assertEqual(files[0].name, "a.txt")

    def test_delete_file_posts_id_and_gsh(self):
        response = FakeResponse(text="1")
        session = FakeSession(response)

        deleted = Cloud(FakeEdupage(session)).delete_file("abc123")

        self.assertTrue(deleted)
        self.assertEqual(
            session.calls[0],
            {
                "url": "https://example.edupage.org/timeline/server/cloud.js?__func=deleteCloudFile",
                "data": {"id": "abc123", "__gsh": "hash"},
                "files": None,
            },
        )

    def test_delete_file_accepts_file_object(self):
        response = FakeResponse(text="1")
        session = FakeSession(response)
        cloud_file = EduCloudFile("abc", "pdf", None, "/files/a.pdf", "a.pdf")

        self.assertTrue(Cloud(FakeEdupage(session)).delete_file(cloud_file))
        self.assertEqual(session.calls[0]["data"]["id"], "abc")

    def test_download_file_returns_bytes(self):
        response = FakeResponse(content=b"file-data")
        session = FakeSession(response)
        cloud_file = EduCloudFile("abc", "pdf", None, "/files/a.pdf", "a.pdf")

        data = Cloud(FakeEdupage(session)).download_file(cloud_file)

        self.assertEqual(data, b"file-data")
        self.assertEqual(
            session.get_calls[0]["url"],
            "https://example.edupage.org/files/a.pdf",
        )

    def test_download_file_to_writes_into_directory(self):
        response = FakeResponse(content=b"file-data")
        session = FakeSession(response)
        cloud_file = EduCloudFile("abc", "pdf", None, "/files/a.pdf", "a.pdf")

        with tempfile.TemporaryDirectory() as directory:
            path = Cloud(FakeEdupage(session)).download_file_to(
                cloud_file, directory
            )

            self.assertEqual(path, Path(directory) / "a.pdf")
            self.assertEqual(path.read_bytes(), b"file-data")


if __name__ == "__main__":
    unittest.main()