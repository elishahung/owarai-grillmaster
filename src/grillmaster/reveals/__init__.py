"""Reveal cuts: where a source block would show a reveal before it is said.

`find` is the agent call: it reads the Japanese draft blocks (the ASR tokens
built without cuts) and quotes where each reveal begins; Python anchors each
quote to an ASR token and keeps the cuts worth making. The transcript stage
then builds `ja.srt` with each kept cut opening a block.
"""
