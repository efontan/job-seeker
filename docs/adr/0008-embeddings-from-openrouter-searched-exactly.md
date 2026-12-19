# Embeddings come from OpenRouter and are searched without an index

Every Job is embedded once, in the background, so the Agent can search by meaning as well as by words. The model is `baai/bge-m3` through OpenRouter: it understands English and Spanish, the languages of the Jobs and of the owner, reads 8192 tokens, and costs $0.01 per million of them (catalog of 2026-12-19), so a thousand Jobs cost about a cent. A local model would avoid the calls, but adds a large dependency and memory use to the home server to save almost nothing. Embedding calls go through the spend ledger like any other Model Call.

The model is fixed in the code, unlike those for Triage and Evaluation. Vectors of different models cannot be compared, and the size of the column (1024) is that of this model's, so changing it takes a migration that empties `job_embeddings`; the worker then fills it again by itself.

Searches compare with every Job instead of using a pgvector index. With some tens of thousands of Jobs that takes milliseconds, always finds the closest, and works together with any filter, while an approximate index can miss Jobs when filters leave out most of what it finds.
