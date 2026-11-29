import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
if importlib.util.find_spec('PySide6') is None:
    QApplication = None
else:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from allocation.gui import WorkspaceWindow
from allocation import storage
from allocation.document import (ProjectList, ProjectEntry, YearEntry, PeopleDoc, PersonEntry,
                                 dump_projects, dump_people, read_projects, read_people)


@unittest.skipUnless(QApplication, 'PySide6가 설치되지 않아 GUI 테스트를 건너뜁니다.')
class AutosaveGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / 'projects.yaml'
        self.people = [self.root / f'people_{year}.yaml' for year in (2026, 2027)]
        projects = ProjectList([ProjectEntry('첫 사업', 'A', '2026-01-01', '2027-12-31',
                            [YearEntry('2026', '2'), YearEntry('2027', '2')]),
                                ProjectEntry('둘 사업', 'B', '2026-01-01', '2027-12-31',
                            [YearEntry('2026', '2'), YearEntry('2027', '2')])], metadata={'note': '보존'})
        self.project.write_text(dump_projects(projects), encoding='utf-8')
        for path, year in zip(self.people, (2026, 2027)):
            doc = PeopleDoc(str(year), [PersonEntry('홍길동', {'A': '1'}, metadata={'code': '001'}),
                                        PersonEntry('김철수', {'B': '1'})])
            path.write_text(dump_people(doc), encoding='utf-8')
        settings = QSettings(str(self.root / 'settings.ini'), QSettings.IniFormat)
        self.window = WorkspaceWindow(settings)
        self.window.warn = lambda *args: self.warnings.append(args)
        self.warnings = []

    def open(self):
        result = self.window.import_files([str(self.project), *map(str, self.people)])
        self.assertEqual(result, ([], []))
        self.window.select_year('2026')
        return self.window

    def contents(self):
        return [path.read_bytes() for path in (self.project, *self.people)]

    def test_commented_source_is_not_silently_overwritten(self):
        original = self.people[0].read_text(encoding='utf-8')
        original = original.replace('    allocations:', '    # 내부 위치\n    allocations:', 1)
        self.people[0].write_text('# 사람 설명\n' + original, encoding='utf-8')
        w = self.open()
        before, cursor = self.contents(), w._autosave.history.cursor
        w.people_editor.reorder_people(['김철수', '홍길동'])
        w.people_editor.people_list.item(1).setText('변경된 사람')
        self.assertFalse(w.flush_autosave())
        self.assertEqual(self.contents(), before)
        self.assertEqual(w._autosave.history.cursor, cursor)
        self.assertTrue(self.warnings)

    def test_commented_cp949_source_is_not_overwritten(self):
        source = self.people[0].read_text(encoding='utf-8').replace('year: 2026', 'year: 2026  # 연도')
        source = source.replace('    allocations:', '    # 내부 위치\n    allocations:', 1)
        self.people[0].write_bytes(source.encode('cp949'))
        w = self.open()
        before = self.contents()
        w.people_editor.reorder_people(['김철수', '홍길동'])
        w.people_editor.people_list.item(1).setText('변경된 사람')
        self.assertFalse(w.flush_autosave())
        self.assertEqual(self.contents(), before)

    def test_structured_scalar_edit_preserves_inline_and_standalone_comments(self):
        source = self.people[0].read_text(encoding='utf-8').replace('year: 2026', 'year: 2026 # 연도').replace(
            '      "A": "1"', '      # 비율 설명\n      "A": "1" # 인라인')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('year: 2026 # 연도', saved)
        self.assertIn('      # 비율 설명\n      "A": "0.9" # 인라인', saved)
        self.assertTrue(w._autosave.move(-1))
        restored = self.people[0].read_text(encoding='utf-8')
        self.assertIn('      # 비율 설명\n      "A": "1" # 인라인', restored)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), saved)

    def test_people_move_keeps_comments_attached_or_positional(self):
        doc = PeopleDoc('2026', [PersonEntry('홍길동', {'A': '1'}), PersonEntry('김철수', {'B': '1'})])
        source = dump_people(doc).replace('  - name: "홍길동"', '  - name: "홍길동" # 홍 주석')
        source = source.replace('  - name: "김철수"', '  # 고정 위치\n  - name: "김철수" # 김 주석')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.reorder_people(['김철수', '홍길동'])
        self.assertTrue(w.flush_autosave())
        result = self.people[0].read_text(encoding='utf-8')
        self.assertLess(result.index('김철수" # 김 주석'), result.index('# 고정 위치'))
        self.assertLess(result.index('# 고정 위치'), result.index('홍길동" # 홍 주석'))

    def test_missing_default_fields_bind_without_changing_original(self):
        source = 'year: 2026 # 연도\npeople:\n  - name: 홍길동 # 사람\n'
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        self.assertIsNotNone(w._autosave)
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)
        w.show_page(w.YAML_PAGE)
        self.assertTrue(w.yaml_panel.select_key('people:2026', prompt_if_dirty=False))
        self.assertEqual(w.yaml_panel.editor.toPlainText(), source)
        changed = source.replace('# 사람', '# 수정')
        w.yaml_panel.editor.setPlainText(changed)
        self.assertTrue(w.yaml_panel.save_current())
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), changed)
        self.assertIsNotNone(w._autosave)

    def test_simple_table_edit_with_missing_defaults_preserves_comments(self):
        source = 'year: 2026 # 연도\npeople:\n  - name: 홍길동 # 이름\n'
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.people_list.setCurrentRow(0)
        w.people_editor.people_list.item(0).setText('홍길순')
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('홍길순 # 이름', saved)
        self.assertIn('year: 2026 # 연도', saved)

    def test_annotated_people_add_then_delete_retains_comments(self):
        source = self.people[0].read_text(encoding='utf-8')
        source = source.replace('  - name: "홍길동"', '  - name: "홍길동" # 첫째')
        source = source.replace('  - name: "김철수"', '  # 자리\n  - name: "김철수" # 둘째')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.add_person()
        self.assertTrue(w.flush_autosave())
        self.assertIn('# 첫째', self.people[0].read_text(encoding='utf-8'))
        w.people_editor.remove_person()
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('# 자리\n  - name: "김철수" # 둘째', saved)
        self.assertIn('# 첫째', saved)

    def test_different_size_people_reorder_through_table(self):
        source = self.people[0].read_text(encoding='utf-8')
        source = source.replace('  - name: "홍길동"', '  - name: "홍길동" # 첫째')
        source = source.replace('  - name: "김철수"', '  # 자리\n  - name: "김철수" # 둘째')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.reorder_people(['김철수', '홍길동'])
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertLess(saved.index('김철수" # 둘째'), saved.index('# 자리'))
        self.assertLess(saved.index('# 자리'), saved.index('홍길동" # 첫째'))
        self.assertIn('code:', saved)

    def test_move_keeps_internal_standalone_comment_at_position(self):
        doc = PeopleDoc('2026', [PersonEntry('홍길동', {'A': '1'}), PersonEntry('김철수', {'B': '1'})])
        source = dump_people(doc).replace('    allocations:', '    # 내부 자리\n    allocations:', 1)
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.reorder_people(['김철수', '홍길동'])
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('  - name: "김철수"\n    # 내부 자리\n    allocations:', saved)

    def test_cp949_ambiguous_comment_preserved_on_table_save(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('A', {'A': '1'})])).split('\n', 1)[1] + '# 징\n'
        self.people[0].write_bytes(source.encode('cp949'))
        self.window.read_encodings[str(self.people[0].resolve())] = 'cp949'
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertTrue(w.flush_autosave())
        result = self.people[0].read_bytes().decode('cp949')
        self.assertIn('# 징', result)
        self.assertNotIn('# ¡', result)

    def test_undo_person_deletion_restores_inline_comment(self):
        source = self.people[0].read_text(encoding='utf-8').replace(
            '  - name: "김철수"', '  - name: "김철수" # 사람 주석')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.people_list.setCurrentRow(1)
        w.people_editor.remove_person()
        self.assertTrue(w.flush_autosave())
        self.assertNotIn('# 사람 주석', self.people[0].read_text(encoding='utf-8'))
        after_deletion = self.people[0].read_bytes()
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.people[0].read_bytes(), after_deletion)
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)

    def test_comment_undo_refuses_external_change(self):
        source = self.people[0].read_text(encoding='utf-8').replace(
            '  - name: "김철수"', '  - name: "김철수" # 보존')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.people_list.setCurrentRow(1)
        w.people_editor.remove_person()
        self.assertTrue(w.flush_autosave())
        cursor = w._autosave.history.cursor
        external = self.people[0].read_bytes() + b'# external\n'
        self.people[0].write_bytes(external)
        with self.assertRaisesRegex(OSError, '외부 변경'):
            w._autosave.move(-1)
        self.assertEqual(self.people[0].read_bytes(), external)
        self.assertEqual(w._autosave.history.cursor, cursor)

    def test_multifile_undo_redo_restores_comments_atomically(self):
        source = self.project.read_text(encoding='utf-8').replace('alias: "A"', 'alias: "A" # 사업 주석')
        self.assertIn('# 사업 주석', source)
        self.project.write_text(source, encoding='utf-8')
        before = self.contents()
        w = self.open()
        w.confirm = lambda *args: True
        w.project_editor.table.setCurrentCell(0, 0)
        w.project_editor.remove_project()
        self.assertTrue(w.flush_autosave(), self.warnings)
        after = self.contents()
        self.assertNotEqual(after, before)
        cursor = w._autosave.history.cursor
        with patch('allocation.autosave.storage.write_bundle', side_effect=OSError('실패')):
            with self.assertRaises(OSError):
                w._autosave.move(-1)
        self.assertEqual(self.contents(), after)
        self.assertEqual(w._autosave.history.cursor, cursor)
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.contents(), before)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.contents(), after)

    def test_people_edit_after_undo_does_not_rewrite_noncanonical_project(self):
        original_project = self.project.read_text(encoding='utf-8').replace('projects:', 'projects:   ', 1)
        self.project.write_text(original_project, encoding='utf-8')
        original_people = self.people[0].read_text(encoding='utf-8').replace('people:', 'people:   ', 1)
        self.people[0].write_text(original_people, encoding='utf-8')
        project_initial = self.project.read_bytes(), self.project.stat().st_mtime_ns
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertTrue(w.flush_autosave())
        self.assertEqual((self.project.read_bytes(), self.project.stat().st_mtime_ns), project_initial)
        self.assertTrue(w._autosave.move(-1))
        w.restore_history_state()
        before = self.project.read_bytes(), self.project.stat().st_mtime_ns
        self.assertEqual(before[0], original_project.encode('utf-8'))
        w.people_editor.allocations.item(0, 1).setText('0.8')
        self.assertTrue(w.flush_autosave())
        self.assertEqual((self.project.read_bytes(), self.project.stat().st_mtime_ns), before)

    def test_person_rename_keeps_same_line_comment(self):
        source = self.people[0].read_text(encoding='utf-8').replace(
            '  - name: "홍길동"', '  - name: "홍길동" # 이름 메모')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.people_list.item(0).setText('홍길순')
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('홍길순" # 이름 메모', saved)
        self.assertIn('김철수', saved)

    def test_delete_last_person_preserves_standalone_comment_and_undo(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('홍길동', {'A': '1'})]))
        source = source.replace('  - name: "홍길동"', '  - name: "홍길동" # 삭제 메모') + '  # 남길 메모\n'
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        w.people_editor.people_list.setCurrentRow(0)
        w.people_editor.remove_person()
        self.assertTrue(w.flush_autosave())
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('people: []', saved)
        self.assertIn('# 남길 메모', saved)
        self.assertNotIn('# 삭제 메모', saved)
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), saved)

    def test_project_delete_references_preserves_comments_and_undo(self):
        for path in self.people:
            text = path.read_text(encoding='utf-8')
            if path == self.people[0]:
                text = text.replace('      "A": "1"', '      "A": "1"\n      "B": "0.5"', 1)
                text = text.replace('      "B": "0.5"', '      "B": "0.5" # 함께 있는 B 주석', 1)
            text = text.replace('      "A": "1"', '      "A": "1" # A 주석')
            text = text.replace('      "B": "1"', '      "B": "1" # B 주석')
            self.assertIn('# A 주석', text)
            path.write_text(text, encoding='utf-8')
        before = self.contents()
        w = self.open()
        w.confirm = lambda *args: True
        w.project_editor.table.setCurrentCell(0, 0)
        w.project_editor.remove_project()
        self.assertTrue(w.flush_autosave(), self.warnings)
        after = self.contents()
        for path in self.people:
            saved = path.read_text(encoding='utf-8')
            self.assertNotIn('# A 주석', saved)
            self.assertIn('"B": "1" # B 주석', saved)
            if path == self.people[0]:
                self.assertIn('"B": "0.5" # 함께 있는 B 주석', saved)
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.contents(), before)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.contents(), after)

    def test_project_delete_reference_failure_rolls_back_comments(self):
        for path in self.people:
            text = path.read_text(encoding='utf-8').replace('      "A": "1"', '      "A": "1" # A 보존')
            path.write_text(text, encoding='utf-8')
        w = self.open()
        w.confirm = lambda *args: True
        before = self.contents()
        cursor = w._autosave.history.cursor
        real_replace, calls = os.replace, []
        def fail_second(source, destination):
            calls.append(destination)
            if len(calls) == 2:
                raise OSError('주입된 교체 실패')
            return real_replace(source, destination)
        with patch('allocation.storage.os.replace', side_effect=fail_second):
            w.project_editor.table.setCurrentCell(0, 0)
            w.project_editor.remove_project()
            self.assertFalse(w.flush_autosave())
        self.assertEqual(self.contents(), before)
        self.assertEqual(w._autosave.history.cursor, cursor)

    def test_first_allocation_preserves_comments_and_other_files_with_history(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('가', {})]))
        source = source.replace('    allocations: {}', '    allocations: {} # 참여율\n    # 참여 자리')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        untouched = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])]
        w.people_editor.add_row()
        w.people_editor.allocations.item(0, 0).setText('A')
        w.people_editor.allocations.item(0, 1).setText('0.5')
        self.assertTrue(w.flush_autosave(), self.warnings)
        saved = self.people[0].read_bytes()
        self.assertIn(b'# ', saved)
        self.assertIn('# 참여율\n    # 참여 자리\n', saved.decode('utf-8'))
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])], untouched)
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.people[0].read_bytes(), saved)
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])], untouched)

    def test_first_person_preserves_comments_other_files_and_history(self):
        source = dump_people(PeopleDoc('2026', []))
        source = source.replace('people: []', 'people: [] # 사람 목록\n  # 사람 자리')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        untouched = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])]
        w.people_editor.add_person()
        self.assertTrue(w.flush_autosave(), self.warnings)
        saved = self.people[0].read_bytes()
        self.assertIn('# 사람 목록\n  # 사람 자리\n', saved.decode('utf-8'))
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), source)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.people[0].read_bytes(), saved)
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])], untouched)

    def test_first_project_preserves_comments_other_files_and_history(self):
        source = dump_projects(ProjectList()).replace('projects: []', 'projects: [] # 사업 목록\n  # 사업 자리')
        self.project.write_text(source, encoding='utf-8')
        w = self.open()
        untouched = [(p.read_bytes(), p.stat().st_mtime_ns) for p in self.people]
        w.project_editor.add_project()
        self.assertTrue(w.flush_autosave(), self.warnings)
        saved = self.project.read_bytes()
        self.assertIn('# 사업 목록\n  # 사업 자리\n', saved.decode('utf-8'))
        self.assertTrue(w._autosave.move(-1))
        self.assertEqual(self.project.read_text(encoding='utf-8'), source)
        self.assertTrue(w._autosave.move(1))
        self.assertEqual(self.project.read_bytes(), saved)
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in self.people], untouched)

    def test_allocation_add_add_edit_delete_with_undo_redo(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('가', {})]))
        source = source.replace('    allocations: {}', '    allocations: {} # 비율\n    # 제자리')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        def close_editor():
            popup = self.app.activePopupWidget()
            if popup is not None:
                popup.hide()
            w.people_editor.allocations.clearFocus()
            w.deleteLater()
            self.app.processEvents()
        self.addCleanup(close_editor)
        other = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])]
        states = [self.people[0].read_bytes()]
        for alias, rate in (('A', '0.4'), ('B', '0.6')):
            w.people_editor.add_row()
            row = w.people_editor.allocations.rowCount() - 1
            w.people_editor.allocations.item(row, 0).setText(alias)
            w.people_editor.allocations.item(row, 1).setText(rate)
            self.assertTrue(w.flush_autosave(), self.warnings)
            states.append(self.people[0].read_bytes())
        w.people_editor.allocations.item(0, 1).setText('0.3')
        self.assertTrue(w.flush_autosave(), self.warnings)
        states.append(self.people[0].read_bytes())
        w.people_editor.allocations.setCurrentCell(1, 0)
        w.people_editor.remove_row()
        self.assertTrue(w.flush_autosave(), self.warnings)
        states.append(self.people[0].read_bytes())
        for expected in reversed(states[:-1]):
            self.assertTrue(w._autosave.move(-1))
            self.assertEqual(self.people[0].read_bytes(), expected)
        for expected in states[1:]:
            self.assertTrue(w._autosave.move(1))
            self.assertEqual(self.people[0].read_bytes(), expected)
        for state in states:
            self.assertIn('# 비율\n    # 제자리'.encode('utf-8'), state)
        self.assertEqual([(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.project, self.people[1])], other)

    def test_new_blank_allocation_then_select_alias_in_separate_saves(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('가', {'A': '0.4'})]))
        source = source.replace('"A": "0.4"', '"A": "0.4" # A 메모')
        self.people[0].write_text(source, encoding='utf-8')
        w = self.open()
        def close_editor():
            popup = self.app.activePopupWidget()
            if popup is not None:
                popup.hide()
            w.people_editor.allocations.clearFocus()
            w.deleteLater()
            self.app.processEvents()
        self.addCleanup(close_editor)
        w.people_editor.add_row()
        self.assertTrue(w.flush_autosave(), self.warnings)
        w.people_editor.allocations.item(1, 0).setText('B')
        self.assertTrue(w.flush_autosave(), self.warnings)
        saved = self.people[0].read_text(encoding='utf-8')
        self.assertIn('"A": "0.4" # A 메모', saved)
        self.assertIn('"B":', saved)

    def test_import_and_rate_save(self):
        paths = [self.project, *self.people]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        w = self.open()
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths])
        self.assertFalse(list(self.root.glob('*.bak')))
        self.assertEqual(w._autosave.history.cursor, 0)
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertIn('⚠', w.people_editor.totals.text())
        self.app.processEvents()
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.people[0].allocations['A'], '0.9')
        self.assertFalse(w.people_dirty['2026'])
        self.assertNotIn('*', w.pages.tabText(w.INPUT_PAGE))
        w.ask_export = lambda _: self.fail('저장 질문이 없어야 합니다')
        self.assertTrue(w.keep_all())

    def test_empty_rate_and_project_delete_keep_metadata(self):
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('')
        self.assertTrue(w.flush_autosave())
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.people[0].allocations['A'], '')
        self.assertIn('참여율', w.people_editor.allocations.item(0, 1).toolTip())
        w.confirm = lambda *args: True
        w.project_editor.table.setCurrentCell(0, 0)
        with patch('allocation.autosave.storage.write_bundle', wraps=storage.write_bundle) as write:
            w.project_editor.remove_project()
            self.assertTrue(w.flush_autosave())
            self.assertEqual(write.call_count, 1)
            self.assertEqual(len(write.call_args.args[0]), 3)
        for path in self.people:
            doc, _ = read_people(path.read_text(encoding='utf-8'))
            self.assertNotIn('A', doc.people[0].allocations)
            self.assertEqual(doc.people[0].metadata, {'code': '001'})
        projects, _ = read_projects(self.project.read_text(encoding='utf-8'))
        self.assertEqual(projects.metadata, {'note': '보존'})

    def test_project_and_people_order_saved(self):
        w = self.open()
        w.project_editor.table.item(0, 0).setText('새 이름')
        w.project_editor.reorder_project_rows([1, 0])
        w.people_editor.reorder_people(['김철수', '홍길동'])
        self.assertTrue(w.flush_autosave())
        projects, _ = read_projects(self.project.read_text(encoding='utf-8'))
        people, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual([(p.alias, p.name) for p in projects], [('B', '둘 사업'), ('A', '새 이름')])
        self.assertEqual([p.name for p in people.people], ['김철수', '홍길동'])

    def test_alias_one_bundle_and_failure_restores(self):
        w = self.open()
        with patch('allocation.autosave.storage.write_bundle', wraps=storage.write_bundle) as write:
            w.project_editor.table.item(0, 1).setText('C')
            self.assertTrue(w.flush_autosave())
            self.assertEqual(write.call_count, 1)
            self.assertEqual(len(write.call_args.args[0]), 3)
        for path in self.people:
            doc, _ = read_people(path.read_text(encoding='utf-8'))
            self.assertIn('C', doc.people[0].allocations)
        before, cursor = self.contents(), w._autosave.history.cursor
        real_replace, calls = os.replace, []
        def fail_second(source, destination):
            calls.append(destination)
            if len(calls) == 2:
                raise OSError('injected failure')
            real_replace(source, destination)
        with patch('allocation.storage.os.replace', side_effect=fail_second):
            w.project_editor.table.item(0, 1).setText('D')
            self.assertFalse(w.flush_autosave())
        self.assertEqual(self.contents(), before)
        self.assertEqual(w.project_editor.table.item(0, 1).text(), 'C')
        self.assertEqual(w._autosave.history.cursor, cursor)
        self.assertTrue(self.warnings)

    def test_external_change_and_unsupported_block(self):
        w = self.open()
        self.people[0].write_text('external', encoding='utf-8')
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertFalse(w.flush_autosave())
        self.assertEqual(self.people[0].read_text(encoding='utf-8'), 'external')
        self.assertEqual(w.people_editor.allocations.item(0, 1).text(), '1')

    def test_unsupported_source_is_never_overwritten(self):
        text = self.people[0].read_text(encoding='utf-8').replace('stage: confirmed', 'stage: confirmed\nunknown_key: retained')
        self.people[0].write_text(text, encoding='utf-8')
        before = self.contents()
        errors, dropped = self.window.import_files([str(self.project), *map(str, self.people)])
        self.assertFalse(errors)
        self.assertTrue(dropped)
        self.window.select_year('2026')
        self.window.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertFalse(self.window.flush_autosave())
        self.assertEqual(self.contents(), before)
        self.assertIn('지원하지 않는', self.warnings[-1][1])

    def test_utf8_bom_preserved(self):
        self.people[0].write_bytes(b'\xef\xbb\xbf' + self.people[0].read_bytes())
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('0.9')
        self.assertTrue(w.flush_autosave())
        self.assertTrue(self.people[0].read_bytes().startswith(b'\xef\xbb\xbf'))
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8-sig'))
        self.assertEqual(doc.people[0].allocations['A'], '0.9')

    def test_undo_redo_restores_encoding_and_allows_further_edits(self):
        source = dump_people(PeopleDoc('2026', [PersonEntry('홍길동', {'A': '1'})])) + '# 징\n'
        original = source.encode('cp949')
        self.people[0].write_bytes(original)
        w = self.open()
        w.confirm = lambda *args: True
        w.people_editor.people_list.item(0).setText('홍길동😀')
        self.assertTrue(w.flush_autosave())
        utf8 = self.people[0].read_bytes()
        self.assertIn('😀', utf8.decode('utf-8'))
        self.assertTrue(w._autosave.move(-1))
        w.restore_history_state()
        self.assertEqual(self.people[0].read_bytes(), original)
        self.assertEqual(w.file_encodings[str(self.people[0].resolve())][0], 'cp949')
        persisted = json.loads(w.settings.value('read_encodings'))
        self.assertEqual(persisted[str(self.people[0].resolve())], 'cp949')
        self.assertTrue(w._autosave.move(1))
        w.restore_history_state()
        self.assertEqual(self.people[0].read_bytes(), utf8)
        self.assertEqual(w.file_encodings[str(self.people[0].resolve())][0], 'utf-8')
        w.people_editor.allocations.item(0, 1).setText('0.8')
        self.assertTrue(w.flush_autosave())
        self.assertIn('# 징', self.people[0].read_bytes().decode('utf-8'))

    def test_cp949_unrepresentable_requires_confirmation(self):
        self.people[0].write_bytes(self.people[0].read_text(encoding='utf-8').encode('cp949'))
        w = self.open()
        before = self.people[0].read_bytes()
        w.confirm = lambda *args: False
        w.people_editor.people_list.item(0).setText('홍길동😀')
        self.assertFalse(w.flush_autosave())
        self.assertEqual(self.people[0].read_bytes(), before)
        self.assertEqual(w.people_editor.doc.people[0].name, '홍길동')
        w.confirm = lambda *args: True
        w.people_editor.people_list.item(0).setText('홍길동😀')
        self.assertTrue(w.flush_autosave())
        self.assertEqual(read_people(self.people[0].read_text(encoding='utf-8'))[0].people[0].name, '홍길동😀')

    def test_rollback_failure_blocks_further_writes(self):
        w = self.open()
        real_replace, calls = os.replace, []
        def fail_after_first(source, destination):
            calls.append(destination)
            if len(calls) >= 2:
                raise OSError('persistent failure')
            real_replace(source, destination)
        with patch('allocation.storage.os.replace', side_effect=fail_after_first):
            w.project_editor.table.item(0, 1).setText('C')
            self.assertFalse(w.flush_autosave())
        self.assertTrue(w._autosave_blocked)
        self.assertIn('복구 파일', self.warnings[-1][1])
        self.assertTrue(list(self.root.glob('.prouman-restore-*')))
        self.assertFalse(w.flush_autosave())

    def test_failed_delete_restores_selected_person(self):
        w = self.open()
        w.people_editor.people_list.setCurrentRow(1)
        before = self.contents()
        with patch('allocation.autosave.storage.write_bundle', side_effect=OSError('실패')):
            w.people_editor.remove_person()
            self.assertFalse(w.flush_autosave())
        self.assertEqual(self.contents(), before)
        self.assertEqual(w.people_editor.current().name, '김철수')
        self.assertEqual([p.name for p in w.people_editor.doc.people], ['홍길동', '김철수'])

    def test_input_fixed_absence_project_grid_and_rename_empty(self):
        w = self.open()
        editor = w.people_editor
        editor.allocations.setCurrentCell(0, 0)
        editor.add_fixed()
        editor.fixed.item(0, 1).setText('0.1')
        editor.add_absence()
        editor.absences.item(0, 0).setText('2026-02-01')
        editor.absences.item(0, 1).setText('2026-02-10')
        editor.absences.item(0, 2).setText('휴직')
        self.assertTrue(w.flush_autosave())
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.people[0].fixed['A'][0], '0.1')
        self.assertEqual(doc.people[0].absences[0].reason, '휴직')
        grid = w.project_editor.grid
        col = w.project_editor.years_shown().index(2026)
        grid.item(0, col).setText('1.5')
        grid.item(0, w.project_editor.YEARS).setText('2, 3')
        self.assertTrue(w.flush_autosave())
        projects, _ = read_projects(self.project.read_text(encoding='utf-8'))
        self.assertEqual(projects[0].years[0].manpower, '1.5')
        self.assertEqual(projects[0].years[0].excluded, '2, 3')
        editor.allocations.item(0, 1).setText('')
        self.assertTrue(w.flush_autosave())
        w.project_editor.table.item(0, 1).setText('C')
        self.assertTrue(w.flush_autosave())
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.people[0].allocations['C'], '')
        self.assertIn('C', doc.people[0].fixed)

    def test_person_and_project_add_name_delete(self):
        w = self.open()
        editor = w.people_editor
        editor.add_person()
        self.assertTrue(w.flush_autosave())
        editor.people_list.currentItem().setText('추가 사람')
        self.assertTrue(w.flush_autosave())
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.people[-1].name, '추가 사람')
        editor.remove_person()
        self.assertTrue(w.flush_autosave())
        self.assertEqual(len(read_people(self.people[0].read_text(encoding='utf-8'))[0].people), 2)
        w.project_editor.add_project()
        self.assertTrue(w.flush_autosave())
        self.assertEqual(len(read_projects(self.project.read_text(encoding='utf-8'))[0]), 3)
        w.confirm = lambda *args: True
        w.project_editor.remove_project()
        self.assertTrue(w.flush_autosave())
        self.assertEqual(len(read_projects(self.project.read_text(encoding='utf-8'))[0]), 2)

    def test_noop_people_and_project_clear_dirty_preserve_redo(self):
        w = self.open()
        w.people_editor.allocations.item(0, 1).setText('0.8')
        self.assertTrue(w.flush_autosave())
        self.assertTrue(w._autosave.move(-1))
        w._restore_autosave(w._autosave.state, False, {'2026'})
        paths = [self.project, *self.people]
        before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths]
        with patch('allocation.autosave.storage.write_bundle', wraps=storage.write_bundle) as write:
            w.people_editor.allocations.item(0, 1).setText('0.9')
            w.people_editor.allocations.item(0, 1).setText('1')
            w.project_editor.table.item(0, 0).setText('임시')
            w.project_editor.table.item(0, 0).setText('첫 사업')
            self.assertTrue(w.flush_autosave())
            self.assertEqual(write.call_count, 0)
        self.assertEqual(before, [(p.read_bytes(), p.stat().st_mtime_ns) for p in paths])
        self.assertFalse(w.people_dirty['2026'])
        self.assertFalse(w.projects_dirty)
        self.assertNotIn('*', w.pages.tabText(w.INPUT_PAGE))
        self.assertEqual(w._autosave.history.cursor, 0)
        self.assertEqual(w._autosave.history.redo_labels(), ['실적·사람 입력 — 참여율 수정'])
        w.ask_export = lambda _: self.fail('무변경 종료 확인이 없어야 합니다')
        self.assertTrue(w.keep_all())

    def test_pin_and_input_share_session(self):
        w = self.open()
        w.project_editor.table.item(0, 0).setText('새 이름')
        self.assertTrue(w.flush_autosave())
        w.show_page(w.RESULT_PAGE)
        self.assertTrue(w.toggle_project_pin('홍길동', 'A'))
        w.project_editor.table.item(0, 0).setText('또 다른 이름')
        self.assertTrue(w.flush_autosave())
        self.assertTrue(w.toggle_project_pin('홍길동', 'A'))
        doc, _ = read_people(self.people[0].read_text(encoding='utf-8'))
        self.assertEqual(doc.metadata, None)
        self.assertEqual(doc.people[0].metadata, {'code': '001'})
        self.assertEqual(doc.people[0].fixed, {})
        self.assertFalse(self.warnings)

    def test_pin_rejects_external_project_dependency_change(self):
        w = self.open()
        w.show_page(w.RESULT_PAGE)
        before = self.people[0].read_bytes()
        changed = self.project.read_bytes() + b'\n# external project change\n'
        self.project.write_bytes(changed)
        self.assertFalse(w.toggle_project_pin('홍길동', 'A'))
        self.assertEqual(self.people[0].read_bytes(), before)
        self.assertEqual(self.project.read_bytes(), changed)
        self.assertEqual(w.people_docs['2026'].people[0].fixed, {})
        self.assertEqual(w._autosave.history.cursor, 0)
        self.assertTrue(any('외부 변경' in text for _, text in self.warnings))


if __name__ == '__main__':
    unittest.main()
