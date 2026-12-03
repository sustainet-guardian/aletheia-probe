# SPDX-License-Identifier: MIT
"""Tests for the venue acronym and venue name rules."""

import pytest

from aletheia_probe.venue_names import booktitle_acronym, name_for_acronym


@pytest.mark.parametrize(
    ("title", "acronym", "name"),
    [
        (
            "Proceedings of the 41th Design Automation Conference, DAC 2004, "
            "San Diego, CA, USA, June 7-11, 2004",
            "DAC",
            "Proceedings of the 41th Design Automation Conference",
        ),
        (
            "WEBIST 2011, Proceedings of the 7th International Conference on Web "
            "Information Systems and Technologies, Noordwijkerhout, The Netherlands",
            "WEBIST",
            "Proceedings of the 7th International Conference on Web Information "
            "Systems and Technologies",
        ),
        (
            "CCS '21: 2021 ACM SIGSAC Conference on Computer and Communications "
            "Security, Virtual Event, Republic of Korea, November 15 - 19, 2021",
            "CCS",
            "CCS '21: 2021 ACM SIGSAC Conference on Computer and Communications "
            "Security",
        ),
        (
            "28th Annual IEEE Conference on Local Computer Networks (LCN 2003), "
            "The Conference on Leading Edge and Practical Computer Networking",
            "LCN",
            "28th Annual IEEE Conference on Local Computer Networks (LCN 2003)",
        ),
        # A name containing a comma is kept whole
        (
            "Asilomar Conference on Signals, Systems and Computers, ACSSC 2012, "
            "Pacific Grove, CA, USA",
            "ACSSC",
            "Asilomar Conference on Signals, Systems and Computers",
        ),
        (
            "Proceedings of the Ninth International Workshop on Natural Language "
            "Processing for Social Media, SocialNLP@NAACL 2021, Online, June 10, 2021",
            "SocialNLP",
            "Proceedings of the Ninth International Workshop on Natural Language "
            "Processing for Social Media",
        ),
    ],
)
def test_name_for_acronym(title: str, acronym: str, name: str) -> None:
    assert name_for_acronym(title, acronym) == name


@pytest.mark.parametrize(
    ("title", "acronym"),
    [
        # The acronym does not occur in the title: no pair
        (
            "Engineering Psychology and Cognitive Ergonomics - 22nd International "
            "Conference, EPCE 2025, Held as Part of the 27th HCI International "
            "Conference, HCII 2025",
            "HCI",
        ),
        # Only a place follows "ACR YEAR" at the start
        ("AFRICON 2007, Pointe aux Piments, Mauritius", "AFRICON"),
        # Only the kind of event precedes "ACR YEAR"
        ("10th International Conference, ACG 2003, Graz, Austria", "ACG"),
        # The acronym only occurs inside the name
        (
            "Proceedings of the ACM SIGCOMM 2010 Conference on Applications, "
            "Technologies, Architectures, and Protocols for Computer Communications",
            "SIGCOMM",
        ),
    ],
)
def test_titles_without_the_acronym_give_no_name(title: str, acronym: str) -> None:
    assert name_for_acronym(title, acronym) is None


@pytest.mark.parametrize(
    ("booktitle", "acronym"),
    [
        ("CCS", "CCS"),
        ("HCI (12)", "HCI"),
        ("SocialNLP@NAACL", "SocialNLP"),
        ("IEEE Symposium on Security and Privacy", None),
    ],
)
def test_booktitle_acronym(booktitle: str, acronym: str | None) -> None:
    assert booktitle_acronym(booktitle) == acronym
