# Job Identity is normalized company + title + location

A Job is deduplicated by a hash of its normalized (lowercased, trimmed, whitespace-collapsed) company name, title and location, not by each Source's native id. This merges the same Job found on several Sources into one Job with many Listings, while keeping same-title openings in different locations apart. We accept that a reposted Job with a reworded title becomes a new Job, and that changing the normalization later means rehashing every stored Job.
