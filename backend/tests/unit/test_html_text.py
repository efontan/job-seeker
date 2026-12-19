import pytest

from job_seeker.html_text import html_to_text, text_to_html


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<p>Python &amp; <b>Go</b>,\n  daily</p><p>SQL</p>", "Python & Go, daily\nSQL"),
        ("<ul><li>One</li><li><p>Two</p></li></ul>", "- One\n- Two"),
        ("<head><title>x</title><body>Job<script>if (a < b) {}</script>", "Job"),
        ("<nav><ul><li>Pricing</li></ul></nav><p>Job</p><footer>Legal</footer>", "Job"),
        ("plain text", "plain text"),
        ("", ""),
    ],
)
def test_html_to_text(html, text) -> None:
    assert html_to_text(html) == text


def test_pasted_text_keeps_its_lines_and_is_never_markup() -> None:
    html = text_to_html("Role <script>\r\n5 < 6\n\n\nStack: R&D\n")
    assert html == "<p>Role &lt;script&gt;<br>5 &lt; 6</p><p>Stack: R&amp;D</p>"
    assert html_to_text(html) == "Role <script>\n5 < 6\nStack: R&D"
