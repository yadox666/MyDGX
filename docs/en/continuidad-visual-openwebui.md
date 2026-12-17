# Character references and video continuity in Open WebUI

If the models are not installed yet, open **Optional models** in MyDGX's image
or video profile and follow the [installation steps](configuracion.md#continue-a-scene-in-open-webui).
The workflows are included with MyDGX; the weights are downloaded on demand.

## Build a character reference sheet

A **character reference sheet** (*model sheet*, or *turnaround* for multiple angles) is a set of consistent images of one character. Start with a front portrait, a three-quarter portrait, and a full-body view. Keep them as separate PNG, JPEG, or WebP files. Use even light and a plain background so the face and clothes are easy to see. Save the approved images and reuse them; replacing them with frames from successive clips tends to compound identity drift.

### Four views in one message

1. Select **Qwen-Image 2.1 Uncensored Omni** (1–3 photos) or **Ideogram 4.6** (1 photo).
2. Attach the photos to this message. In Omni, put the main photo first and use the others to show the same person from different angles. The command doesn't reuse photos from earlier turns.
3. Send `--reference-sheet` (`--character-sheet` and `--ficha-personaje` also work). Optionally add `character: …` or `personaje: …` to specify appearance, clothing or expression. Example: `--reference-sheet character: Keep the same person and outfit, with a slight smile.`

MyDGX requests one **1536 × 864 (16:9)** image with front, left profile, right three-quarter and back views against a continuous gray backdrop, with the feet visible. The sheet uses its own prompt even with enhancement enabled; a `--prompter` flag next to the sheet command is ignored. The command doesn't change the model's saved resolution. Check the likeness and crop approved views for reuse. To animate, attach **one cropped view**, not the whole sheet.

### Six panels with close-ups

With the same models and photos, send `--reference-sheet-6b` (`--ficha-personaje-6b` also works). It also accepts `character: …`. MyDGX requests one square **1280 × 1280** image split into six panels with a gray backdrop and thin white gutters. The top row shows full-body front, left profile and back views. The bottom row shows close-ups of the same three angles, from the head to mid-chest. Use it when you need a clear look at the face, the hair, or the back of a hairstyle. It has no three-quarter view; use the four-view sheet if you need one.

### Alternative: generate the views separately

1. **Front portrait:** Use Z-Image-Turbo for a quick draft or Qwen-Image Omni from text. Example: “Front-facing photographic reference of [adult character and distinguishing features]. Head and shoulders, neutral expression, visible hairline, soft even lighting, plain gray background. One person, no text.”
2. **Three-quarter view:** In Qwen-Image Omni, attach the approved front portrait. Example: “Turn the person's head about 45 degrees. Keep both eyes visible. Preserve the face shape, hairline, hair, clothes, lighting and background. Change only the angle.”
3. **Full body:** Attach the same front portrait again in Qwen-Image Omni. Example: “Show the same person standing at ease, head to shoes, with [build and outfit]. Keep the reference face and hair. Soft even light, gray background, waist-height camera, no wide-angle distortion.”

To make a reference from video, select **Qwen-Image 2.1 Uncensored Omni**, attach one MP4 or WebM (up to 64 MB, no separate photo), and ask for a portrait. The DGX uses the **first decodable frame** as the image reference. It does not scan for the best face. If the clip opens on a fade or an obscured face, trim it or attach your chosen still. Keep the approved portrait as the source for subsequent views.

## Edit the last image with Qwen Omni

1. Select **Qwen-Image 2.1 Uncensored Omni**. Start from text or attach **one to three photos** (64 MiB total by default). Put the main image first: it guides the canvas aspect ratio. Say what to use from the other photos.
2. To refine the result, stay in the same branch and send a message without attachments: `--raw Change only the jacket to navy. Keep the face, lighting and background.` Qwen edits **its latest image in that branch**, including images Open WebUI saved as local files, without mixing the original photos back in. If the saved result can’t be loaded, MyDGX stops and asks you to reattach it.
3. If an edit goes wrong, regenerate that turn or attach the last approved image to replace the source. Start a new chat for an unrelated image. If Open WebUI truncates the history, reattach the image to continue editing.

These are prompt-based edits, not masked edits. Check the areas you wanted to keep. Reattach the master photos if you want to go back to them.

## Start or continue a scene

In the Open WebUI model picker, select **MiniMax H3 · Continue Scene** (`minimax-h3-continue`). It appears when the **MiniMax H3 · 10Eros-Max Ref2VA** profile is in use and its [official encoder is installed](configuracion.md#continue-a-scene-in-open-webui). Pick a named model for repeatable results: generic `comfyui-image` and `comfyui-video` aliases can point to different models when your MyDGX profiles change.

- **Start from a reference sheet:** Open a new chat with **Continue Scene**, attach up to three approved character photos, and describe the shot. References guide appearance and wardrobe; none is locked as the opening frame.
- **Start from an exact still:** Use **LTX-2.5 Distilled** or an H3 image-to-video profile and attach the still. Describe the action after the opening pose. After the clip is generated, you can switch to **Continue Scene** in that same chat.
- **Keep going with an opening-still model:** With no attachment, LTX-2.5 and the H3 image-to-video profiles start from the newest visual in the branch. A previous clip contributes its **last frame**, so "continue" picks up where it ended. A drawn image or an earlier photo is used as it is. The reply says which one it used. Start the message with `--texto` (or `--text`) to generate from text alone. Only one frame carries over, without motion, audio or identity photos; use **Continue Scene** for those.
- **Extend a clip:** In the branch that contains the previous clip, ask what happens next. To use an external clip or replace the source, attach an MP4 or WebM (up to 64 MB and about one second or longer). The upload takes precedence over chat history; links are not downloaded.
- **New angle or setting:** Start a new chat with the same reference photos and no previous clip. Use the exact-still workflow if composition matters. Continuing a scene is for extending the current shot, not for replacing a cut.

Example continuation: “She slows down and looks back over her right shoulder without stopping. Keep the same coat, lighting, framing and camera movement. One continuous shot, no cuts.”

MyDGX uses the last **22 frames at 24 fps** (about **0.9 seconds**) and any audio in that section as a guide. With the original settings, each answer adds **5.17 seconds** without repeating the guide or joining the clips. Review the seam, identity, movement and lighting before extending the next segment. Retry from the last approved clip if the identity drifts. Edit continuous speech or music separately.

## Chain images and video with `--script`

In a new **saved** Open WebUI chat, select any model from your local MyDGX connection. Attach up to **three** PNG, JPEG, or WebP photos directly to the message that starts with `--script`. For example:

```text
--script Rainy street

--prompt1 Create a medium shot of the character in a red coat under a streetlight.
--prompt2 Change only the coat to dark blue. Keep the face, framing and lighting.
--prompt3 Start on this still. The character walks slowly toward the camera.
--prompt4 Continue the same shot. The character stops and looks to the left.
```

MyDGX checks the entire plan, then queues it in the background. **Qwen-Image Omni** creates the first still with the attached photos and edits it in step 2. **MiniMax H3 10Eros** animates that still in step 3. **H3 · Continue Scene** uses the end of that clip and the original photos in step 4. Install the matching managed profiles and the Continue Scene encoder. The script uses each profile's generation settings and skips automatic prompt enhancement. You don't need to switch models.

- **Draft:** Send `--script My project` with the photos, add `--prompt1`, `--prompt2`, etc. (or `--prompt 1`) in later turns, then send `--script run`. Each chat has one current project and supports up to eight consecutive steps.
- **Clarify:** If MyDGX can't infer the intent, resend that step with `image`, `video` or `continue` before the description. `video` after an image animates that still. `continue` needs a previous clip.
- **Review:** `--script status` checks progress; `--script show 2` opens step 2 in the chat. Each clip is saved separately; the script doesn't stitch clips together.
- **Revise or resume:** `--script run 2` stops after step 2. `--script cancel` stops the queue after the current render. `--script retry` resumes from the first unfinished step. Changing a numbered prompt keeps earlier results and invalidates that step and everything after it; send `--script run` again.

The DGX stores the project and renders so you can reopen the same chat and pick up where you left off. Run in stages if you want to check likeness or approve the still before committing to video.

## What stays in context?

**Continue Scene** uses the current instruction, the newest reference-photo set it receives, and the last compatible video in the current branch unless you attach another. It does not reconstruct the scene from older written prompts. Repeat details that neither the photos nor the clip show. To change one photo, reattach the complete set you want to use.

Other MyDGX visual workflows generally use the current message and its supported attachments. Text and vision models may read previous chat messages, but a video visible in the interface is not necessarily a video they can analyze. If Open WebUI trims or summarizes a long chat, reattach the media you still need.

## Improve a prompt, or keep it exactly as written

- **Editing an image:** Say exactly what should change and what must stay. **Animating a still:** Ask for one short action after the opening frame. **Continuing a clip:** Lead with the next movement and specify only the camera, light, wardrobe, or audio details that must stay.
- **`--enhance` / `--prompter` / `--mejora`:** Use when you have a rough idea. The gateway runs the configured prompter for this turn, even if the Open WebUI function is disabled or automatic enhancement is off. With the function on, the chat shows "Enhancing prompt…" and the rewritten prompt above the result. Without it, the gateway writes "Mejorando el prompt…" as soon as it starts and adds the rewritten prompt above the image or video. If the reply is malformed, the gateway retries with a simpler format. If it gets no usable prompt, no render starts.
- **`--raw`:** Use for exact wording, known-good reference instructions, quoted signage or fair model comparisons. It skips enhancement for this turn.
- **`--translate` / `--traduce`:** Translate between Spanish and English in either direction without invoking the selected model or rendering. Copy the translation into a new message when you want to use it.
- **`--help` / `-ayuda`:** Show available commands and each visual workflow's attachment limits and continuity features without invoking a model.

Place the command at the start of the message. In a new chat, open **Suggestions** for short editable examples for the selected model. Add any references before sending.

## Which model should I pick?

These are capabilities of the installed MyDGX workflows, not of every release of the original models.

To change output size or clip length, open **Profiles → the model → ⚙ Generation settings**. The settings apply to the next Open WebUI generation for that model and take effect without restarting. **Restore original settings** returns to the bundled workflow defaults. H3 can use 7.29 seconds at 960 × 544, or 1280 × 736 at 5.17 seconds. The higher resolution and longer duration cannot be combined. Continue Scene has its own settings; keep resolution consistent through a shot to avoid reframing the overlap.

Image presets include square canvases at **768, 1024, or 1536 px** per side and landscape or portrait at **1344 × 768** or **768 × 1344**. Qwen Omni and Ideogram preserve the reference's approximate aspect ratio when editing; the selected size sets the pixel budget. Image-to-video workflows that detect a portrait reference swap the width and height. Keep the original settings or reduce one setting for drafts: larger presets can take several minutes on a DGX Spark.

### Image

- **Qwen-Image 2.1 Uncensored Omni:** Edit from up to three photos, revise its latest image in the chat branch, or use the opening frame of an uploaded video. Also generates from text in a fresh chat.
- **Ideogram 4.6:** Posters, covers, packaging and single-image layout edits. Quote exact text and verify spelling.
- **Ideogram 4.6 · Skin Texture:** Portraits with natural skin detail, from text or by editing one attached photo. With a photo the adapter runs lighter (0.5 instead of 0.65) to keep the likeness. It also accepts `--reference-sheet`. Compare the result with regular Ideogram 4.6 if the face drifts.
- **Z-Image-Turbo:** Quick faces and composition drafts from text. No image references.
- **Qwen-Image 2.1 Turbo:** Detailed compositions from text. Switch to Omni for reference edits.
- **FLUX 3 Image Klein:** Art direction, lighting and style from text. This workflow is not an image editor.
- **MOSS-Image SFT:** Text-heavy layouts and infographics. Specify the reading order and check the rendered text.
- **MOSS-Image NSFW Uncensored:** Photographic adult portraits from text. Use Omni if you need to reuse a face.
- **FLUX.1 Schnell FP8:** Quick composition drafts from text. Use Ideogram for precise typography.

Install **Skin Texture** from **Profiles → Image → Optional models**. Click **Download**, then **Use** to add it to Open WebUI alongside the current primary model. It reuses Ideogram's INT8 checkpoint, encoder and VAE; if they are installed, only the [public 212 MB adapter](https://huggingface.co/rdg0409/ideogram-4.6-dev-skin-texture-lora) is needed. A fresh install still requires access to the [non-commercial base](https://huggingface.co/ideogram-ai/Ideogram-4.6-dev-Comfy).

Describe the framing and light, for example `--raw Close-up portrait of an adult by a window, natural freckles, soft side light, relaxed expression`. The profile adds `skntxtr`, uses strength **0.65** and **12 steps**, and skips Ideogram's built-in Magic Prompt. `--raw` also bypasses MyDGX prompt enhancement for that turn. To isolate the LoRA in ComfyUI, compare strengths **0** and **0.65** in the same graph with the same seed, prompt and resolution; regular Ideogram also changes the Magic Prompt path.

### Video

- **LTX-2.5 Distilled:** Animate a single opening still with movement and audio. Keep action and camera movement simple. Profiles can raise output to **6.04 seconds** or **1536 × 832 px**, separately.
- **MiniMax H3 · 10Eros-Max v1.0:** H3 text-to-video or single-still animation. Specify action, camera, and audio; do not attach a whole reference sheet.
- **MiniMax H3 · 10Eros-Max Ref2VA:** Compose a new shot from two references, with `<Picture 1>` for the character and `<Picture 2>` for the location. No video input. **Continue Scene** uses a different encoder and supports up to three identity photos.
- **MiniMax H3 · Extreme Realism LoRA:** A slower option for a realistic shot from text or an opening still. Settle the composition before using it.
- **MiniMax H3 · Natural Facial Motion:** For close-ups, dialogue, blinking and changes in gaze. Use text or attach one opening still. No trigger word, reference video or automatic continuation. Default output is **960 × 544 px at 24 fps**, **5.17 seconds** with audio.
- **MiniMax H3 · Continue Scene:** Extend an existing shot or start from master photos. It does not pin both an exact opening and an exact ending frame.
- **Wan 2.1 T2V 1.3B:** Quick text-to-video motion sketches without references or audio. Profiles can raise output to **3.38 seconds** or **960 × 544 px**, separately.
- **Wan 2.2 T2V A14B:** Heavier text-to-video workflow, also without references or audio. Select it only if installed and listed. Profiles can raise duration to **6.06 seconds** or offer **960 × 544 px** for a lighter draft.

To install **Natural Facial Motion**, request access from the [author's repository](https://huggingface.co/SOLRICKS/Natural-Facial-Motion-MiniMax-H3). Once approved, use that account's read token in MyDGX's Hugging Face settings. Go to **Profiles → Video → Optional models → Natural Facial Motion → Download**, then click **Use**. It appears by name in Open WebUI and leaves an installed primary model selected. The installer verifies the v1 adapter's SHA‑256; if Extreme Realism's FL2VA checkpoint, encoder and VAEs are already installed, only the 596 MB adapter is needed. It doesn't load the Extreme Realism LoRA or patch the 10Eros Turbo checkpoint. Check the author's access terms and the [H3 license](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE).

For a practical comparison, give Natural Facial Motion and Extreme Realism the same opening still, `--raw` prompt, resolution and duration. Watch whether blinks, gaze and eyebrow motion fit the action without changing the face. Both profiles use an adapter, so this compares their outputs, not the effect of the new LoRA against the unmodified checkpoint.
