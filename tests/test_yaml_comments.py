import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from allocation.yaml_comment_guard import preserve_scalar_edits, reject_comment_loss


class CommentMoveTests(unittest.TestCase):
    def test_identical_commented_copy_is_allowed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'copy.yaml'
            data = b'items:\n  - A # note\n'
            path.write_bytes(data)
            reject_comment_loss([(path, data)])

    def test_no_final_newline_move_and_delete_keep_standalone_slot(self):
        source = 'people:\n  - name: A # A\n  # slot\n  - name: B # B'
        moved = preserve_scalar_edits(source, 'people:\n- name: B\n- name: A\n')
        self.assertIn('name: B # B\n  # slot\n  - name: A # A', moved)
        deleted = preserve_scalar_edits(source, 'people:\n- name: B\n')
        self.assertIn('name: B # B\n  # slot', deleted)

    def test_internal_standalone_comment_stays_at_slot_on_move(self):
        source = ('people:\n  - name: A # A\n    # internal position\n    value: 1 # one\n'
                  '  - name: B # B\n    value: 2 # two\n')
        target = 'people:\n- name: B\n  value: 2\n- name: A\n  value: 1\n'
        result = preserve_scalar_edits(source, target)
        self.assertEqual(result, ('people:\n  - name: B # B\n    # internal position\n'
                                  '    value: 2 # two\n  - name: A # A\n    value: 1 # one\n'))

    def test_boundary_after_short_item_stays_between_longer_item_slots(self):
        source = ('people:\n  - name: A # A\n    value: 1\n  # boundary\n'
                  '  - name: B # B\n    nested:\n      value: 2\n')
        target = 'people:\n- name: B\n  nested:\n    value: 2\n- name: A\n  value: 1\n'
        result = preserve_scalar_edits(source, target)
        self.assertIn('      value: 2\n  # boundary\n  - name: A # A', result)

    def test_crlf_scalar_move_without_final_newline_keeps_crlf(self):
        source = 'items:\r\n  - A # a\r\n  - B # b'
        target = 'items:\n- B\n- A\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'items:\r\n  - B # b\r\n  - A # a')

    def test_delete_mapping_key_keeps_other_and_standalone_comments(self):
        source = ('allocations: # total\n  A: "1" # A note\n'
                  '  # slot\n  B: "2" # B note\n')
        result = preserve_scalar_edits(source, 'allocations:\n  B: "2"\n')
        self.assertIn('# slot\n  B: "2" # B note', result)
        self.assertIn('allocations: # total', result)
        self.assertNotIn('# A note', result)
        empty = preserve_scalar_edits('allocations: # total\n  # standalone\n  A: "1" # A note\n',
                                      'allocations: {}\n')
        self.assertIn('allocations: {} # total', empty)
        self.assertIn('# standalone', empty)
        self.assertNotIn('# A note', empty)

    def test_delete_last_person_keeps_standalone_comments(self):
        source = ('year: 2026\npeople: # list note\n  # before\n'
                  '  - name: A # A note\n    # inside\n    value: 1 # value note\n  # after\n')
        result = preserve_scalar_edits(source, 'year: 2026\npeople: []\n')
        self.assertIn('people: [] # list note', result)
        for comment in ('# before', '# inside', '# after'):
            self.assertIn(comment, result)
        self.assertNotIn('# A note', result)
        self.assertNotIn('# value note', result)

    def test_rename_one_person_without_move_keeps_inline_comment(self):
        source = 'people:\n  - name: A # A note\n    value: 1\n  - name: B # B note\n    value: 2\n'
        target = 'people:\n- name: C\n  value: 1\n- name: B\n  value: 2\n'
        result = preserve_scalar_edits(source, target)
        self.assertIn('- name: C # A note', result)
        self.assertIn('- name: B # B note', result)

    def test_first_allocation_crlf_with_sibling_preserves_comments_and_newlines(self):
        source = 'allocations: {} # rates\r\n  # slot\r\nother: keep'
        target = 'allocations:\n  A: "0.5"\nother: keep\n'
        result = preserve_scalar_edits(source, target)
        self.assertEqual(result, 'allocations:  # rates\r\n  # slot\r\n  A: "0.5"\r\nother: keep')

    def test_mapping_insert_with_existing_value_edit_keeps_comments(self):
        source = 'allocations:\n  A: "1" # A\n  # boundary\n  C: "3" # C\n'
        target = 'allocations:\n  A: "1"\n  B: "2"\n  C: "4"\n'
        result = preserve_scalar_edits(source, target)
        self.assertEqual(result, 'allocations:\n  A: "1" # A\n  # boundary\n  B: "2"\n  C: "4" # C\n')

    def test_mapping_multiple_insertions_and_crlf_end_without_newline(self):
        source = 'allocations:\r\n  A: "1" # A\r\n  # tail'
        target = 'allocations:\n  X: "0"\n  A: "1"\n  B: "2"\n  C: "3"\n'
        result = preserve_scalar_edits(source, target)
        self.assertEqual(result, 'allocations:\r\n  X: "0"\r\n  A: "1" # A\r\n  # tail\r\n  B: "2"\r\n  C: "3"')

    def test_mapping_middle_insert_preserves_comments_and_rejects_reorder(self):
        source = ('allocations:\n  A: "1" # A\n  # position\n  C: "3" # C\n')
        target = 'allocations:\n  A: "1"\n  B: "2"\n  C: "3"\n'
        result = preserve_scalar_edits(source, target)
        self.assertEqual(result, 'allocations:\n  A: "1" # A\n  # position\n  B: "2"\n  C: "3" # C\n')
        with self.assertRaises(ValueError):
            preserve_scalar_edits(source, 'allocations:\n  C: "3"\n  B: "2"\n  A: "1"\n')

    def test_first_allocation_preserves_empty_mapping_comments(self):
        source = 'allocations: {} # rates\n  # before first\n'
        target = 'allocations:\n  A: "0.5"\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'allocations:  # rates\n  # before first\n  A: "0.5"\n')

    def test_first_person_preserves_empty_list_comments(self):
        source = 'people: [] # list\n  # slot\n'
        target = 'people:\n  - name: A\n    allocations: {}\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'people:  # list\n  # slot\n  - name: A\n    allocations: {}\n')

    def test_first_project_preserves_empty_list_comments(self):
        source = 'projects: [] # list\n  # slot\n'
        target = 'projects:\n  - alias: A\n    name: Alpha\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'projects:  # list\n  # slot\n  - alias: A\n    name: Alpha\n')

    def test_project_move_different_lengths_preserves_comment_slots(self):
        source = ('projects:\n  - alias: A # A\n    name: Alpha\n    extra: 1 # data\n'
                  '  # boundary\n  - alias: B # B\n    name: Beta\n')
        target = 'projects:\n- alias: B\n  name: Beta\n- alias: A\n  name: Alpha\n  extra: 1\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'projects:\n  - alias: B # B\n    name: Beta\n'
                         '  # boundary\n  - alias: A # A\n    name: Alpha\n    extra: 1 # data\n')

    def test_differently_sized_people_move_preserves_comment_slots(self):
        source = ('people:\n  - name: A # A\n    values:\n      X: 1 # X\n'
                  '  # slot\n  - name: B # B\n    value: 2 # two\n')
        target = 'people:\n- name: B\n  value: 2\n- name: A\n  values:\n    X: 1\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'people:\n  - name: B # B\n    value: 2 # two\n'
                         '  # slot\n  - name: A # A\n    values:\n      X: 1 # X\n')

    def test_add_and_delete_preserve_positional_comments(self):
        source = ('people:\n  - name: A # A\n    value: 1\n'
                  '  # slot\n  - name: B # B\n    value: 2\n')
        added = 'people:\n- name: A\n  value: 1\n- name: B\n  value: 2\n- name: C\n  value: 3\n'
        after_add = preserve_scalar_edits(source, added)
        self.assertIn('  # slot\n  - name: B # B', after_add)
        self.assertIn('- name: C', after_add)
        deleted = 'people:\n- name: B\n  value: 2\n'
        after_delete = preserve_scalar_edits(source, deleted)
        self.assertIn('# slot', after_delete)
        self.assertIn('name: B # B', after_delete)
        self.assertNotIn('# A', after_delete)

    def test_move_plus_scalar_change_does_not_reassign_comments(self):
        source = 'items:\n  - A # a\n  - B # b\n'
        with self.assertRaises(ValueError):
            preserve_scalar_edits(source, 'items:\n- B\n- C\n')

    def test_move_plus_mapping_identity_change_does_not_reassign_comments(self):
        source = 'people:\n  - name: A # a\n  - name: B # b\n'
        with self.assertRaises(ValueError):
            preserve_scalar_edits(source, 'people:\n- name: B\n- name: C\n')

    def test_mapping_entry_move_keeps_standalone_line_positions(self):
        source = ('people:\n  - name: A # A name\n    value: 1 # A value\n'
                  '  # positional note\n  - name: B # B name\n    value: 2 # B value\n')
        target = 'people:\n- name: B\n  value: 2\n- name: A\n  value: 1\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'people:\n  - name: B # B name\n    value: 2 # B value\n'
                         '  # positional note\n  - name: A # A name\n    value: 1 # A value\n')

    def test_single_line_sequence_moves_inline_comments_only(self):
        source = 'items:\n  - A # A note\n  # fixed between slots\n  - B # B note\n'
        target = 'items:\n- B\n- A\n'
        self.assertEqual(preserve_scalar_edits(source, target),
                         'items:\n  - B # B note\n  # fixed between slots\n  - A # A note\n')
