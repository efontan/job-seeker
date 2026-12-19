# Conversations are stored in a format of our own

What the Agent did to answer each question (the tools it used, with what arguments, and what they returned) is stored as `TurnMemory`, defined in the Agent's interface, next to the question and the answer. The Agent translates it to and from PydanticAI's messages. Storing those messages as they are would need no translation, but would tie years of Conversations to a framework that ADR 0002 keeps replaceable, and a new version of it could make them unreadable.

The model's reasoning, token counts and provider metadata are not kept, and neither are tool calls that were refused and made again: none is needed to go on with a Conversation. Calls made at the same time are remembered as one after another.

The format has a version. A change that makes stored memories unreadable raises it, and the older ones must still be read. A turn whose memory can't be read is remembered by its question and answer alone, so the Conversation goes on.
