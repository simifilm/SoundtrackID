"""Film + composer metadata enrichment."""

from soundtrackid import __version__

# How the lookups introduce themselves to MusicBrainz and Wikidata, which ask
# every program for a contact: the project's repository.
USER_AGENT = f"SoundtrackID/{__version__} (https://github.com/simifilm/SoundtrackID)"


def escape_sparql_string(s: str) -> str:
    """`s` to put between the double quotes of a Wikidata (SPARQL) query."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def sparql_labels(s: str) -> str:
    """`s` as an English label and as one for all languages ("mul"), for a
    VALUES clause: Wikidata keeps many a title and name in "mul" alone."""
    safe = escape_sparql_string(s)
    return f'"{safe}"@en "{safe}"@mul'
