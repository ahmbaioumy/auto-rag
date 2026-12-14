from __future__ import annotations

import unittest

from tools.check_agent_skills import parse_agent_frontmatter, parse_frontmatter


class SkillFrontmatterTests(unittest.TestCase):
    def test_valid_quoted_colon_description(self) -> None:
        text = '---\nname: sample-skill\ndescription: "Use for SQL: schema and query planning."\n---\n# Skill\n'
        self.assertEqual(parse_frontmatter(text, "sample-skill")["description"], "Use for SQL: schema and query planning.")

    def test_manual_only_flag_is_boolean(self) -> None:
        text = "---\nname: sample-skill\ndescription: Use for sample tasks.\ndisable-model-invocation: true\n---\n"
        self.assertIs(parse_frontmatter(text, "sample-skill")["disable-model-invocation"], True)

    def test_rejects_unquoted_colon(self) -> None:
        text = "---\nname: sample-skill\ndescription: Use for SQL: schema and query planning.\n---\n"
        with self.assertRaisesRegex(ValueError, "quote the value"):
            parse_frontmatter(text, "sample-skill")

    def test_rejects_name_case_mismatch(self) -> None:
        text = "---\nname: Sample-skill\ndescription: Use for sample tasks.\n---\n"
        with self.assertRaisesRegex(ValueError, "lowercase"):
            parse_frontmatter(text, "sample-skill")

    def test_rejects_directory_name_mismatch(self) -> None:
        text = "---\nname: other-skill\ndescription: Use for sample tasks.\n---\n"
        with self.assertRaisesRegex(ValueError, "does not match"):
            parse_frontmatter(text, "sample-skill")

    def test_rejects_duplicate_key(self) -> None:
        text = "---\nname: sample-skill\nname: sample-skill\ndescription: Use for sample tasks.\n---\n"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_frontmatter(text, "sample-skill")

    def test_rejects_invalid_manual_flag(self) -> None:
        text = "---\nname: sample-skill\ndescription: Use for sample tasks.\ndisable-model-invocation: yes\n---\n"
        with self.assertRaisesRegex(ValueError, "true or false"):
            parse_frontmatter(text, "sample-skill")

    def test_rejects_bom(self) -> None:
        text = '\ufeff---\nname: sample-skill\ndescription: Use for sample tasks.\n---\n'
        with self.assertRaisesRegex(ValueError, "BOM"):
            parse_frontmatter(text, "sample-skill")

    def test_valid_agent_profile(self) -> None:
        text = "---\nname: sample-agent\ndescription: Read-only project reviewer.\ntools: Read, Grep, Glob\n---\n# Agent\n"
        self.assertEqual(parse_agent_frontmatter(text, "sample-agent")["tools"], "Read, Grep, Glob")

    def test_agent_name_matches_filename(self) -> None:
        text = "---\nname: other-agent\ndescription: Read-only project reviewer.\ntools: Read, Grep\n---\n"
        with self.assertRaisesRegex(ValueError, "does not match"):
            parse_agent_frontmatter(text, "sample-agent")

    def test_agent_requires_declared_tools(self) -> None:
        text = "---\nname: sample-agent\ndescription: Read-only project reviewer.\ntools: Read, , Grep\n---\n"
        with self.assertRaisesRegex(ValueError, "non-empty comma-separated"):
            parse_agent_frontmatter(text, "sample-agent")


if __name__ == "__main__":
    unittest.main()
