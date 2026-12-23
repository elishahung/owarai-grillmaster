"""Speech recognition and the Japanese source SRT built from it.

`mai` sends the episode's audio to Azure's MAI-Transcribe-2, keeps the raw
response as `asr.json` and turns it into provider-neutral
`model.WordToken`s; `srt_builder` turns those into subtitle blocks;
`timing` checks a response for collapsed timings. Nothing here reads settings:
callers pass credentials and paths.
"""
