"""All decisions-API wording used by the posts search page.

Jev judges one narrow thing per post: does the post cover what the reader asked
for? Code turns the Noul probability into a percent that the page slider filters
on. Edit wording here, never inline.
"""

from rsstag.decisions.models import NoulQuestion

QUESTION_NAME: str = "matches_query"


def post_matches_query(query: str) -> NoulQuestion:
    return NoulQuestion(
        instructions=f"Does `post` cover what the reader is looking for: {query}",
        criteria={
            "true": f"The main subject of the post, or a substantial part of it, is what "
            f"the reader is looking for: {query}",
            "false": "The post is about a different subject; the reader's topic is absent "
            "or appears only in passing, such as in a list, a link or an advertisement.",
        },
    )
