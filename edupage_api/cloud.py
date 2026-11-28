import json
from dataclasses import dataclass, field
from io import TextIOWrapper
from pathlib import Path

from edupage_api.exceptions import (
    ExpiredSessionException,
    FailedToUploadFileException,
    RequestError,
)
from edupage_api.module import EdupageModule, Module, ModuleHelper


def _school_url(subdomain: str, url: str | None) -> str | None:
    if not url:
        return None
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if url.startswith("//"):
        return f"https:{url}"
    host = f"https://{subdomain}.edupage.org"
    return f"{host}{url}" if url.startswith("/") else f"{host}/{url}"


@dataclass
class EduCloudFile:
    cloud_id: str | None
    extension: str | None
    file_type: str | None
    file: str | None
    name: str | None
    size: int | None = None
    path: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    def get_url(self, edupage: EdupageModule):
        """Get url of given `EduCloudFile`.

        Args:
            edupage (EdupageModule): `Edupage` object.

        Returns:
            str: Direct URL to file.
        """

        return _school_url(edupage.subdomain, self.file or self.path)

    @property
    def remote_id(self) -> str | None:
        """The id used by the cloud delete endpoint."""

        return self.cloud_id or self.path

    @staticmethod
    def parse(data: dict):
        """Parse `EduCloudFile` data from an upload response.

        Args:
            data (dict): Data to parse.

        Returns:
            EduCloudFile: `EduCloudFile` object.
        """

        path = data.get("file") or data.get("path")
        extension = data.get("extension")
        if extension is None and isinstance(path, str) and "." in path.rsplit("/", 1)[-1]:
            extension = path.rsplit(".", 1)[-1]

        return EduCloudFile(
            data.get("cloudid") or data.get("id"),
            extension,
            data.get("type"),
            path,
            data.get("name"),
            size=_as_int(data.get("size") or data.get("filesize")),
            path=path,
            raw=data,
        )

    @staticmethod
    def parse_list_item(data: dict):
        """Parse one file from the cloud file-list endpoint."""

        path = data.get("path") or data.get("file")
        return EduCloudFile(
            cloud_id=data.get("id") or data.get("cloudid"),
            extension=data.get("extension"),
            file_type=data.get("type"),
            file=path,
            name=data.get("name"),
            size=_as_int(data.get("size") or data.get("filesize")),
            path=path,
            raw=data,
        )


def _as_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class Cloud(Module):
    def _host(self) -> str:
        return f"https://{self.edupage.subdomain}.edupage.org"

    def _gsh(self) -> str:
        return self.edupage.gsec_hash or ""

    @ModuleHelper.logged_in
    def upload_file(self, fd: TextIOWrapper) -> EduCloudFile:
        """Upload file to EduPage cloud.

        The file will be hosted forever (and for free) on EduPage's servers. The file is tied to
        your user account, but anybody with a link can view it.

        **Warning!** EduPage limits file size to 50 MB and the file can have only some extensions.
        You can find all supported file extensions on this
        [Edupage help site](https://help.edupage.org/?p=u1/u113/u132/u362/u467).

        If you are willing to upload some files, you will probably have to increase the request
        timeout.

        ```
        >>> with open("image.jpg", "rb") as f:
        ...     edupage.cloud_upload(f)
        <edupage_api.cloud.EduCloudFile object at 0x10b107550>
        ```

        Args:
            fd (TextIOWrapper): File you want to upload.

        Raises:
            FailedToUploadFileException: There was a problem with uploading your file.

        Returns:
            EduCloudFile: `EduCloudFile` object.
        """

        request_url = f"{self._host()}/timeline/?akcia=uploadAtt"

        files = {"att": fd}

        response = self.edupage.session.post(request_url, files=files).content.decode()

        try:
            response_json = json.loads(response)
            if response_json.get("status") != "ok":
                raise FailedToUploadFileException("Edupage returned a failing status")

            metadata = response_json.get("data")
            return EduCloudFile.parse(metadata)
        except json.JSONDecodeError:
            raise FailedToUploadFileException("Failed to decode json response")

    @ModuleHelper.logged_in
    def list_files(self) -> list[EduCloudFile]:
        """List the files stored in the logged-in user's EduPage cloud.

        Returns:
            list[EduCloudFile]: The cloud files, in the order EduPage returns them.
        """

        response = self.edupage.session.post(
            f"{self._host()}/timeline/server/cloud.js?__func=cloudFileList",
            data={"__gsh": self._gsh()},
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in getattr(response, "url", ""):
            raise ExpiredSessionException(
                "EduPage redirected the cloud request to the login page."
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise RequestError(
                f"EduPage returned invalid cloud data: {error}"
            ) from error

        if not isinstance(payload, dict):
            return []

        container = payload.get("r")
        if isinstance(container, dict):
            files = container.get("files") or container.get("items")
        else:
            files = payload.get("files") or (
                container if isinstance(container, list) else None
            )

        if isinstance(files, dict):
            files = list(files.values())

        if not isinstance(files, list):
            return []

        return [
            EduCloudFile.parse_list_item(item)
            for item in files
            if isinstance(item, dict)
        ]

    @ModuleHelper.logged_in
    def delete_file(self, file: EduCloudFile | int | str) -> bool:
        """Delete a file from the EduPage cloud.

        Args:
            file (Union[EduCloudFile, int, str]): File object or its cloud id.

        Returns:
            bool: Whether EduPage accepted the deletion.
        """

        file_id = file.remote_id if isinstance(file, EduCloudFile) else str(file)
        if not file_id:
            raise ValueError("The cloud file has no id")

        response = self.edupage.session.post(
            f"{self._host()}/timeline/server/cloud.js?__func=deleteCloudFile",
            data={"id": file_id, "__gsh": self._gsh()},
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        text = (response.text or "").strip()
        return bool(text) and text != "0"

    @ModuleHelper.logged_in
    def download_file(self, file: EduCloudFile | str) -> bytes:
        """Download a cloud file and return its raw bytes.

        Args:
            file (Union[EduCloudFile, str]): File object or its ``file``/``path``.

        Returns:
            bytes: The raw file contents.
        """

        url = (
            file.get_url(self.edupage)
            if isinstance(file, EduCloudFile)
            else _school_url(self.edupage.subdomain, str(file))
        )
        if not url:
            raise RequestError("The cloud file has no download URL")

        response = self.edupage.session.get(
            url,
            headers={
                "Referer": f"{self._host()}/",
                "X-Requested-With": "XMLHttpRequest",
            },
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in getattr(response, "url", ""):
            raise ExpiredSessionException(
                "EduPage redirected the download request to the login page."
            )

        return response.content

    @ModuleHelper.logged_in
    def download_file_to(
        self, file: EduCloudFile | str, destination: str | Path
    ) -> Path:
        """Download a cloud file into ``destination``.

        If ``destination`` is an existing directory, the file keeps its name.

        Returns:
            pathlib.Path: The written file.
        """

        path = Path(destination)
        if path.is_dir():
            name = file.name if isinstance(file, EduCloudFile) else None
            if not name:
                source = file.file if isinstance(file, EduCloudFile) else str(file)
                name = str(source).rsplit("/", 1)[-1] or "cloud-file"
            path = path / name

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.download_file(file))
        return path