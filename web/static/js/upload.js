const titleInput = document.getElementById("title");
const videoInput = document.getElementById("video");
const uploadButton = document.getElementById("upload-btn");

const uploadProgress = document.getElementById("upload-progress");
const uploadStatus = document.getElementById("upload-status");
const transcodeStatus = document.getElementById("transcode-status");

const MAX_UPLOAD_SIZE = 5 * 1024 ** 3;

let uploading = false;

function validateInput() {
    const title = titleInput.value.trim();
    const file = videoInput.files[0];

    uploadButton.disabled =
        uploading ||
        title.length === 0 ||
        title.length > 100 ||
        !file ||
        file.size === 0 ||
        file.size > MAX_UPLOAD_SIZE;
}

titleInput.addEventListener("input", validateInput);
videoInput.addEventListener("change", validateInput);


async function createUpload(title, sizeBytes) {
    const response = await fetch("/api/uploads", {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        body: JSON.stringify({
            title: title,
            size_bytes: sizeBytes
        })
    });

    const data = await response.json();

    if (!response.ok) {
        throw new Error(data.error || "Failed to create upload");
    }

    return data;
}


function uploadToS3(uploadUrl, file) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();

        xhr.open("PUT", uploadUrl);

        xhr.upload.onprogress = (event) => {
            if (event.lengthComputable) {
                const percent = Math.round(
                    event.loaded / event.total * 100
                );

                uploadProgress.value = percent;
                uploadStatus.textContent = `Uploading: ${percent}%`;
            }
        };

        xhr.onload = () => {
            if (xhr.status >= 200 && xhr.status < 300) {
                resolve();
            } else {
                reject(new Error(`S3 upload failed: ${xhr.status}`));
            }
        };

        xhr.onerror = () => {
            reject(new Error("Network error during upload"));
        };

        xhr.onabort = () => {
            reject(new Error("Upload cancelled"));
        };

        xhr.send(file);
    });
}


uploadButton.addEventListener("click", async () => {
    const title = titleInput.value.trim();
    const file = videoInput.files[0];

    if (uploadButton.disabled || !file) {
        return;
    }

    uploading = true;
    validateInput();

    titleInput.disabled = true;
    videoInput.disabled = true;

    uploadProgress.value = 0;

    try {
        uploadStatus.textContent = "Preparing upload...";

        const data = await createUpload(title, file.size);

        await uploadToS3(data.upload_url, file);

        uploadProgress.value = 100;
        uploadStatus.textContent = "Upload completed!";

        transcodeStatus.textContent = "Waiting for worker...";

        titleInput.value = "";
        videoInput.value = "";

    } catch (error) {
        uploadStatus.textContent = error.message;

    } finally {
        uploading = false;

        titleInput.disabled = false;
        videoInput.disabled = false;

        validateInput();
    }
});

validateInput();