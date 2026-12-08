
import os
import json
import base64
import hashlib
import hmac
import requests
from io import BytesIO
from PIL import Image


def env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"Missing environment variable: {name}")
    return value


def send_callback(payload):
    secret = env("WEBHOOK_SECRET")
    callback_url = env("CALLBACK_URL")

    signed_payload = json.dumps(
        payload,
        separators=(",", ":"),
        ensure_ascii=False
    )

    signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    response = requests.post(
        callback_url,
        json={
            "signed_payload": signed_payload,
            "signature": signature
        },
        timeout=30
    )
    response.raise_for_status()


def main():
    job_id = env("JOB_ID")
    width = int(env("WIDTH"))
    height = int(env("HEIGHT"))

    if width != 1024 or height != 1536:
        raise ValueError("Only 1024x1536 portrait images are allowed.")

    prompt = env("PROMPT")
    style = os.environ.get("STYLE_PROMPT", "").strip()
    negative = os.environ.get("NEGATIVE_PROMPT", "").strip()

    full_prompt = prompt
    if style:
        full_prompt += "\nStyle: " + style
    if negative:
        full_prompt += "\nAvoid: " + negative

    account_id = env("CF_ACCOUNT_ID")
    cf_token = env("CF_API_TOKEN")
    imgbb_key = env("IMGBB_API_KEY")

    # Generate image using Cloudflare FLUX.2 Klein 4B
    cf_url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        + account_id
        + "/ai/run/@cf/black-forest-labs/flux-2-klein-4b"
    )

    response = requests.post(
        cf_url,
        headers={"Authorization": f"Bearer {cf_token}"},
        files={
            "prompt": (None, full_prompt),
            "width": (None, str(width)),
            "height": (None, str(height))
        },
        timeout=240
    )
    response.raise_for_status()

    result = response.json()
    image_b64 = (
        result.get("result", {}).get("image")
        or result.get("image")
    )

    if not image_b64:
        raise RuntimeError(
            "Cloudflare did not return an image: "
            + json.dumps(result)[:1000]
        )

    image_bytes = base64.b64decode(image_b64)

    # Validate image dimensions
    image = Image.open(BytesIO(image_bytes))
    image.load()

    if image.size != (1024, 1536):
        raise ValueError(
            f"Unexpected image size: {image.size}. "
            "Expected 1024x1536."
        )

    # Upload image to ImgBB
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")

    upload = requests.post(
        "https://api.imgbb.com/1/upload",
        data={
            "key": imgbb_key,
            "image": image_base64,
            "name": f"ai-image-{job_id}"
        },
        timeout=120
    )
    upload.raise_for_status()

    upload_data = upload.json()

    if not upload_data.get("success"):
        raise RuntimeError(
            "ImgBB upload failed: " + json.dumps(upload_data)[:1000]
        )

    image_url = upload_data["data"]["url"]

    # Send successful result to Google Sheets
    send_callback({
        "job_id": job_id,
        "status": "Completed",
        "image_url": image_url
    })

    print("Image generated and uploaded successfully.")
    print("Job ID:", job_id)


if __name__ == "__main__":
    job_id = os.environ.get("JOB_ID", "unknown")

    try:
        main()
    except Exception as error:
        print("ERROR:", str(error))

        try:
            send_callback({
                "job_id": job_id,
                "status": "Error",
                "error": str(error)[:1500]
            })
        except Exception as callback_error:
            print("Callback also failed:", str(callback_error))

        raise
