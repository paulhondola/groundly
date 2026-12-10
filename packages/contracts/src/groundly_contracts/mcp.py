"""What every Groundly MCP surface (Core's /mcp and the stdio relay) tells the host model."""

SERVER_INSTRUCTIONS = """Groundly serves local, indexed course knowledge bases. Each \
`subject` is one university course: its slides, notes and past exams.

When the student asks about a subject, retrieve before you answer. Do not answer from your \
own knowledge of the topic — a course's definitions, notation and emphasis are what the \
student is graded on, and general knowledge is not a substitute for them. Whichever groundly \
tools you have been given are enough to do this. Cite what you use: every chunk carries a \
`groundly://` uri that resolves to a document and page."""
"""The retrieval norm, stated once for the whole server. Never rank one tool above another
here: a host given a subset of tools falls back to answering from memory."""
