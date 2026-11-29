"""임시 안전장치: 주석을 버리는 구조화 저장은 거부한다."""
import yaml

from .text_encoding import decode_yaml


def comment_positions(text):
    """스칼라 내부의 #을 제외하고 YAML 주석 위치를 찾는다."""
    try:
        spans = [(token.start_mark.index, token.end_mark.index)
                 for token in yaml.scan(text) if isinstance(token, yaml.ScalarToken)]
    except yaml.YAMLError as exc:
        raise ValueError('원본 YAML 주석을 안전하게 검사할 수 없습니다.') from exc
    return [index for index, char in enumerate(text)
            if char == '#' and (index == 0 or text[index - 1].isspace())
            and not any(start <= index < end for start, end in spans)]


def preserve_scalar_edits(source, target):
    """동일 구조의 단일 행 스칼라 변경만 원문 위치에 적용한다."""
    positions = comment_positions(source)
    if not positions:
        return target
    end = source.find('\n', positions[-1])
    end = len(source) if end < 0 else end + 1
    prefix = source[:end]
    if (all(not line.strip() or line.lstrip().startswith('#') for line in prefix.splitlines())
            and target.startswith(prefix) and comment_positions(target) == positions):
        return target
    tokens = list(yaml.scan(source))
    if any(isinstance(t, (yaml.AliasToken, yaml.AnchorToken)) for t in tokens):
        raise ValueError('주석이 있는 YAML 앵커/별칭은 안전하게 저장할 수 없습니다.')
    old, new = yaml.compose(source), yaml.compose(target)
    edits = []

    def identity(node):
        if isinstance(node, yaml.MappingNode):
            fields = {k.value: v.value for k, v in node.value
                      if isinstance(k, yaml.ScalarNode) and isinstance(v, yaml.ScalarNode)}
            return fields.get('alias', fields.get('name'))
        return None

    def rewrite_entries(a, b):
        if (a.flow_style or b.flow_style or not a.value or not b.value
                or not all(isinstance(n, yaml.MappingNode) for n in a.value + b.value)):
            return False
        old_ids, new_ids = list(map(identity, a.value)), list(map(identity, b.value))
        if (None in old_ids or None in new_ids or len(set(old_ids)) != len(old_ids)
                or len(set(new_ids)) != len(new_ids)):
            raise ValueError('항목 식별자가 불명확하여 주석을 보존할 수 없습니다.')
        # 기존 항목 수정과 순서/개수 변경의 조합은 소속을 추측하지 않는다.
        for item, name in zip(b.value, new_ids):
            if name in old_ids and yaml.safe_load(yaml.serialize(item)) != yaml.safe_load(
                    yaml.serialize(a.value[old_ids.index(name)])):
                raise ValueError('항목 수정과 구조 변경을 동시에 보존할 수 없습니다.')
        def no_multiline(node):
            if isinstance(node, yaml.ScalarNode):
                return node.start_mark.line == node.end_mark.line
            if isinstance(node, yaml.MappingNode):
                return all(no_multiline(k) and no_multiline(v) for k, v in node.value)
            return all(no_multiline(item) for item in node.value)

        if not all(no_multiline(node) for node in a.value):
            raise ValueError('여러 줄 스칼라가 있는 항목 이동은 안전하게 저장할 수 없습니다.')
        lines, new_lines = source.splitlines(keepends=True), target.splitlines(keepends=True)
        offsets, pos = [], 0
        for line in lines:
            offsets.append(pos)
            pos += len(line)
        offsets.append(pos)
        groups, slots = [], []
        for i, node in enumerate(a.value):
            start = node.start_mark.line
            end = (a.value[i + 1].start_mark.line if i + 1 < len(a.value)
                   else node.end_mark.line + (1 if node.end_mark.column else 0))
            part = lines[start:end]
            code, anchors = [], []
            for line in part:
                if not line.strip() or line.lstrip().startswith('#'):
                    anchors.append((len(code), line))
                else:
                    code.append(line)
            if not code:
                raise ValueError('빈 항목의 주석 위치가 모호합니다.')
            groups.append(code)
            slots.append([(index, line, index < len(code)) for index, line in anchors])
        source_indent = len(lines[a.value[0].start_mark.line]) - len(lines[a.value[0].start_mark.line].lstrip())
        rendered = []
        for node, name in zip(b.value, new_ids):
            if name in old_ids:
                rendered.append(groups[old_ids.index(name)])
            else:
                start = node.start_mark.line
                end = node.end_mark.line + (1 if node.end_mark.column else 0)
                part = new_lines[start:end]
                indent = len(part[0]) - len(part[0].lstrip())
                if any(line.strip() and len(line) - len(line.lstrip()) < indent for line in part):
                    raise ValueError('새 항목 들여쓰기를 안전하게 맞출 수 없습니다.')
                rendered.append([(' ' * source_indent + line[indent:]) if line.strip() else line
                                 for line in part])
        # 독립 주석은 항목이 아니라 목록의 위치에 속한다. 마지막 줄이
        # 개행 없이 이동해도 다음 항목/주석과 합쳐지지 않아야 한다.
        pieces = []
        for i, code in enumerate(rendered):
            anchors = slots[i] if i < len(slots) else []
            if any(internal and index >= len(code) for index, _, internal in anchors):
                raise ValueError('항목 크기가 달라 내부 주석 위치를 보존할 수 없습니다.')
            for j, line in enumerate(code):
                pieces.extend(comment for index, comment, internal in anchors if internal and index == j)
                pieces.append(line)
            pieces.extend(comment for _, comment, internal in anchors if not internal)
        for anchors in slots[len(rendered):]:
            if any(internal for _, _, internal in anchors):
                raise ValueError('삭제된 위치의 내부 주석을 보존할 수 없습니다.')
            pieces.extend(comment for _, comment, _ in anchors)
        newline = '\r\n' if '\r\n' in source else '\n'
        out = ''
        for piece in pieces:
            if out and piece and not out.endswith(('\n', '\r')):
                out += newline
            out += piece
        start = offsets[a.value[0].start_mark.line]
        last = a.value[-1].end_mark.line + (1 if a.value[-1].end_mark.column else 0)
        if offsets[last] == len(source) and not source.endswith(('\n', '\r')):
            out = out.rstrip('\r\n')
        edits.append((start, offsets[last], out))
        return True

    def empty_block_collection(key, node, marker):
        if node.flow_style or not node.value or key.start_mark.line == node.start_mark.line:
            return False
        for token in yaml.scan(source):
            if (isinstance(token, yaml.ScalarToken) and node.start_mark.index <= token.start_mark.index < node.end_mark.index
                    and token.start_mark.line != token.end_mark.line):
                raise ValueError('여러 줄 스칼라 삭제 시 주석 위치를 보존할 수 없습니다.')
        colon = source.find(':', key.end_mark.index)
        key_line_end = source.find('\n', key.end_mark.index)
        if colon < 0 or (key_line_end >= 0 and colon >= key_line_end):
            raise ValueError('빈 목록으로 바꿀 위치를 찾을 수 없습니다.')
        lines = source.splitlines(keepends=True)
        offsets, offset = [], 0
        for line in lines:
            offsets.append(offset)
            offset += len(line)
        offsets.append(offset)
        start = node.start_mark.line
        end = node.end_mark.line
        if end < len(lines) and lines[end][:node.end_mark.column].strip():
            end += 1
        retained = ''.join(line for line in lines[start:end]
                           if not line.strip() or line.lstrip().startswith('#'))
        edits.append((colon + 1, colon + 1, ' ' + marker))
        edits.append((offsets[start], offsets[end], retained))
        return True

    def expand_empty_collection(old_key, old_node, new_key, new_node):
        if (old_node.value or not new_node.value or not old_node.flow_style or new_node.flow_style
                or source[old_node.start_mark.index:old_node.end_mark.index] not in ('[]', '{}')
                or old_key.start_mark.line != old_node.start_mark.line):
            return False
        source_lines = source.splitlines(keepends=True)
        target_lines = target.splitlines(keepends=True)
        old_line = source_lines[old_key.start_mark.line]
        new_line = target_lines[new_key.start_mark.line]
        if old_line[:old_key.start_mark.column].strip() or new_line[:new_key.start_mark.column].strip():
            raise ValueError('빈 항목의 들여쓰기를 안전하게 해석할 수 없습니다.')
        line_end = source.find('\n', old_node.end_mark.index)
        line_end = len(source) if line_end < 0 else line_end
        suffix = source[old_node.end_mark.index:line_end].strip()
        if suffix and not suffix.startswith('#'):
            raise ValueError('빈 항목 뒤의 내용을 안전하게 해석할 수 없습니다.')
        start_line = new_node.start_mark.line
        end_line = new_node.end_mark.line
        if end_line < len(target_lines) and target_lines[end_line][:new_node.end_mark.column].strip():
            end_line += 1
        body_lines = target_lines[start_line:end_line]
        if not body_lines:
            raise ValueError('첫 항목을 찾을 수 없습니다.')
        base = len(new_line) - len(new_line.lstrip(' '))
        desired = len(old_line) - len(old_line.lstrip(' '))
        if any(line.strip() and len(line) - len(line.lstrip(' ')) < base for line in body_lines):
            raise ValueError('첫 항목의 들여쓰기가 모호합니다.')
        target_offsets = [0]
        for line in target_lines:
            target_offsets.append(target_offsets[-1] + len(line))
        if any(target_offsets[start_line] <= pos < target_offsets[end_line] for pos in comment_positions(target)):
            raise ValueError('추가할 항목의 주석을 안전하게 보존할 수 없습니다.')
        body = ''.join((' ' * desired + line[base:]) if line.strip() else line for line in body_lines)
        newline = '\r\n' if '\r\n' in source else '\n'
        if newline == '\r\n' and ('\n' in source.replace('\r\n', '') or '\r' in source.replace('\r\n', '')):
            raise ValueError('혼합 줄바꿈 원본은 안전하게 변경할 수 없습니다.')
        body = body.replace('\r\n', '\n').replace('\n', newline)
        insert = line_end + (1 if line_end < len(source) else 0)
        while insert < len(source):
            end = source.find('\n', insert)
            end = len(source) if end < 0 else end + 1
            line = source[insert:end]
            if line.strip() and not line.lstrip().startswith('#'):
                break
            insert = end
        if insert and source[insert - 1] not in '\r\n':
            body = newline + body
        if insert < len(source) and not body.endswith(('\r', '\n')):
            body += newline
        if insert == len(source) and not source.endswith(('\n', '\r')):
            body = body.rstrip('\r\n')
        edits.append((old_node.start_mark.index, old_node.end_mark.index, ''))
        edits.append((insert, insert, body))
        return True

    def visit(a, b, context=None):
        if type(a) is not type(b):
            raise ValueError('주석이 있는 YAML 구조 변경은 안전하게 저장할 수 없습니다.')
        if isinstance(a, yaml.ScalarNode):
            if (a.tag, a.value) != (b.tag, b.value):
                if a.start_mark.line != a.end_mark.line or b.start_mark.line != b.end_mark.line:
                    raise ValueError('여러 줄 스칼라는 안전하게 변경할 수 없습니다.')
                edits.append((a.start_mark.index, a.end_mark.index,
                              target[b.start_mark.index:b.end_mark.index]))
        elif isinstance(a, yaml.MappingNode):
            if len(a.value) != len(b.value):
                if context not in {'allocations', 'draft', 'priorities', 'fixed'} or a.flow_style:
                    raise ValueError('주석이 있는 YAML 키 추가/삭제는 안전하게 저장할 수 없습니다.')
                old_keys = [(k.tag, k.value) for k, _ in a.value if isinstance(k, yaml.ScalarNode)]
                new_keys = [(k.tag, k.value) for k, _ in b.value if isinstance(k, yaml.ScalarNode)]
                if (len(old_keys) != len(a.value) or len(new_keys) != len(b.value)
                        or len(set(old_keys)) != len(old_keys) or len(set(new_keys)) != len(new_keys)):
                    raise ValueError('키가 중복되거나 식별할 수 없습니다.')
                if len(new_keys) > len(old_keys):
                    if [key for key in new_keys if key in old_keys] != old_keys:
                        raise ValueError('키 추가와 이동을 안전하게 구분할 수 없습니다.')
                    insertions = {}
                    newline = '\r\n' if '\r\n' in source else '\n'
                    if newline == '\r\n' and ('\n' in source.replace('\r\n', '') or '\r' in source.replace('\r\n', '')):
                        raise ValueError('혼합 줄바꿈 원본은 안전하게 변경할 수 없습니다.')
                    first_key = a.value[0][0]
                    source_indent = source[first_key.start_mark.index - first_key.start_mark.column:first_key.start_mark.index]
                    if source_indent.strip():
                        raise ValueError('매핑 들여쓰기가 모호합니다.')
                    for index, ((key, value), identity_key) in enumerate(zip(b.value, new_keys)):
                        if identity_key in old_keys:
                            visit(a.value[old_keys.index(identity_key)][1], value)
                            continue
                        if key.start_mark.line != value.end_mark.line or value.end_mark.column == 0:
                            raise ValueError('여러 줄 키 추가는 안전하게 보존할 수 없습니다.')
                        target_start = target.rfind('\n', 0, key.start_mark.index) + 1
                        target_end = target.find('\n', value.end_mark.index)
                        target_end = len(target) if target_end < 0 else target_end + 1
                        target_prefix = target[target_start:key.start_mark.index]
                        if target_prefix.strip():
                            raise ValueError('새 매핑 키 들여쓰기가 모호합니다.')
                        line = source_indent + target[key.start_mark.index:target_end].rstrip('\r\n') + newline
                        following = next((k for k in new_keys[index + 1:] if k in old_keys), None)
                        if following is not None:
                            next_key = a.value[old_keys.index(following)][0]
                            offset = source.rfind('\n', 0, next_key.start_mark.index) + 1
                        else:
                            last_key, last_value = a.value[-1]
                            if last_key.start_mark.line != last_value.end_mark.line:
                                raise ValueError('여러 줄 키 뒤에 안전하게 추가할 수 없습니다.')
                            offset = source.find('\n', last_value.end_mark.index)
                            offset = len(source) if offset < 0 else offset + 1
                            while offset < len(source):
                                end = source.find('\n', offset)
                                end = len(source) if end < 0 else end + 1
                                part = source[offset:end]
                                if part.strip() and not part.lstrip().startswith('#'):
                                    break
                                offset = end
                        insertions.setdefault(offset, []).append(line)
                    for offset, lines in insertions.items():
                        addition = ''.join(lines)
                        if offset and source[offset - 1] not in '\r\n':
                            addition = newline + addition
                        if offset == len(source) and not source.endswith(('\n', '\r')):
                            addition = addition.rstrip('\r\n')
                        edits.append((offset, offset, addition))
                    return
                if [key for key in old_keys if key in new_keys] != new_keys:
                    raise ValueError('키 삭제와 이동을 안전하게 구분할 수 없습니다.')
                for (key, value), identity_key in zip(a.value, old_keys):
                    if identity_key in new_keys:
                        visit(value, b.value[new_keys.index(identity_key)][1])
                    else:
                        if key.start_mark.line != value.end_mark.line or value.end_mark.column == 0:
                            raise ValueError('여러 줄 키 삭제는 안전하게 보존할 수 없습니다.')
                        start = source.rfind('\n', 0, key.start_mark.index) + 1
                        end = source.find('\n', value.end_mark.index)
                        end = len(source) if end < 0 else end + 1
                        edits.append((start, end, ''))
                return
            if context in {'allocations', 'draft', 'priorities', 'fixed'} and a.value:
                if all(isinstance(k, yaml.ScalarNode) for k, _ in a.value + b.value):
                    old_keys = [(key.tag, key.value) for key, _ in a.value]
                    new_keys = [(key.tag, key.value) for key, _ in b.value]
                    changed = [i for i, (old, new) in enumerate(zip(old_keys, new_keys)) if old != new]
                    if changed:
                        if (a.flow_style or len(changed) != 1 or len(set(old_keys)) != len(old_keys)
                                or len(set(new_keys)) != len(new_keys)
                                or old_keys[changed[0]] in new_keys or new_keys[changed[0]] in old_keys):
                            raise ValueError('키 이동과 변경을 안전하게 구분할 수 없습니다.')
                        for (old_key, old_value), (new_key, new_value) in zip(a.value, b.value):
                            visit(old_key, new_key)
                            visit(old_value, new_value)
                        return
            for (ak, av), (bk, bv) in zip(a.value, b.value):
                if not isinstance(ak, yaml.ScalarNode) or (ak.tag, ak.value) != (bk.tag, bk.value):
                    raise ValueError('주석이 있는 YAML 키 변경/이동은 안전하게 저장할 수 없습니다.')
                if (ak.value in {'people', 'projects'} and isinstance(av, yaml.SequenceNode)
                        and isinstance(bv, yaml.SequenceNode) and not av.value and bv.value
                        and expand_empty_collection(ak, av, bk, bv)):
                    continue
                if (ak.value in {'allocations', 'draft', 'priorities', 'fixed'}
                        and isinstance(av, yaml.MappingNode) and isinstance(bv, yaml.MappingNode)
                        and not av.value and bv.value and expand_empty_collection(ak, av, bk, bv)):
                    continue
                if (isinstance(av, yaml.SequenceNode) and isinstance(bv, yaml.SequenceNode)
                        and len(av.value) == 1 and not bv.value and empty_block_collection(ak, av, '[]')):
                    continue
                if (ak.value in {'allocations', 'draft', 'priorities', 'fixed'}
                        and isinstance(av, yaml.MappingNode) and isinstance(bv, yaml.MappingNode)
                        and av.value and not bv.value and empty_block_collection(ak, av, '{}')):
                    continue
                visit(av, bv, ak.value)
        elif isinstance(a, yaml.SequenceNode):
            if all(isinstance(n, yaml.MappingNode) for n in a.value + b.value) and max(len(a.value), len(b.value)) > 1:
                old_ids, new_ids = list(map(identity, a.value)), list(map(identity, b.value))
                if old_ids != new_ids:
                    removed = set(old_ids) - set(new_ids)
                    added = set(new_ids) - set(old_ids)
                    if removed and added:
                        changed = [i for i, (old_id, new_id) in enumerate(zip(old_ids, new_ids))
                                   if old_id != new_id]
                        if (len(old_ids) == len(new_ids) and len(changed) == 1
                                and len(set(old_ids)) == len(old_ids) and len(set(new_ids)) == len(new_ids)
                                and None not in old_ids and None not in new_ids):
                            for old_item, new_item in zip(a.value, b.value):
                                visit(old_item, new_item)
                            return
                        raise ValueError('이동과 이름 변경을 구분할 수 없습니다.')
                    if rewrite_entries(a, b):
                        return
            if len(a.value) != len(b.value):
                raise ValueError('주석이 있는 YAML 항목 추가/삭제는 안전하게 저장할 수 없습니다.')
            if all(isinstance(n, yaml.ScalarNode) for n in a.value + b.value):
                values_a = [(n.tag, n.value) for n in a.value]
                values_b = [(n.tag, n.value) for n in b.value]
                if values_a != values_b and sorted(values_a) == sorted(values_b):
                    if len(set(values_a)) != len(values_a) or a.flow_style:
                        raise ValueError('중복 또는 흐름 형식의 항목 이동은 안전하게 저장할 수 없습니다.')
                    lines = []
                    for n in a.value:
                        start = source.rfind('\n', 0, n.start_mark.index) + 1
                        end = source.find('\n', n.end_mark.index)
                        end = len(source) if end < 0 else end
                        if end > start and source[end - 1] == '\r':
                            end -= 1
                        line = source[start:end]
                        if n.start_mark.line != n.end_mark.line or not line.lstrip().startswith('- '):
                            raise ValueError('여러 줄 항목 이동은 안전하게 저장할 수 없습니다.')
                        lines.append((start, end, line))
                    if len({start for start, _, _ in lines}) != len(lines):
                        raise ValueError('같은 줄의 항목 이동은 안전하게 저장할 수 없습니다.')
                    for index, (start, end, _) in enumerate(lines):
                        edits.append((start, end, lines[values_a.index(values_b[index])][2]))
                    return
                if values_a != values_b and len(values_a) > 1:
                    raise ValueError('목록 값 변경과 이동을 구분할 수 없어 저장할 수 없습니다.')
            ids_a, ids_b = list(map(identity, a.value)), list(map(identity, b.value))
            if len(ids_a) > 1 and ids_a != ids_b and sorted(x for x in ids_a if x) != sorted(x for x in ids_b if x):
                raise ValueError('항목 이름 변경과 이동을 구분할 수 없어 저장할 수 없습니다.')
            if len(a.value) > 1 and (None in ids_a or len(set(ids_a)) != len(ids_a)):
                if any(yaml.safe_load(yaml.serialize(x)) != yaml.safe_load(yaml.serialize(y))
                       for x, y in zip(a.value, b.value)):
                    raise ValueError('항목의 식별이 불확실하여 저장할 수 없습니다.')
            if ids_a != ids_b and sorted(x for x in ids_a if x) == sorted(x for x in ids_b if x):
                if (a.flow_style or None in ids_a or len(set(ids_a)) != len(ids_a)
                        or any(yaml.safe_load(yaml.serialize(a.value[ids_a.index(i)]))
                               != yaml.safe_load(yaml.serialize(item)) for i, item in zip(ids_b, b.value))):
                    raise ValueError('모호한 항목 이동은 안전하게 저장할 수 없습니다.')

                def single_line_scalars(node):
                    if isinstance(node, yaml.ScalarNode):
                        return node.start_mark.line == node.end_mark.line
                    if isinstance(node, yaml.MappingNode):
                        return all(single_line_scalars(k) and single_line_scalars(v) for k, v in node.value)
                    return all(single_line_scalars(v) for v in node.value)

                if not all(single_line_scalars(node) for node in a.value):
                    raise ValueError('여러 줄 스칼라가 있는 항목 이동은 안전하게 저장할 수 없습니다.')
                lines = source.splitlines(keepends=True)
                offsets = []
                offset = 0
                for line in lines:
                    offsets.append(offset)
                    offset += len(line)
                groups = []
                for index, node in enumerate(a.value):
                    start = node.start_mark.line
                    end = (a.value[index + 1].start_mark.line if index + 1 < len(a.value)
                           else node.end_mark.line)
                    group = []
                    for line_no in range(start, end):
                        line = lines[line_no].rstrip('\r\n')
                        if line.strip() and not line.lstrip().startswith('#'):
                            group.append((offsets[line_no], offsets[line_no] + len(line), line))
                    groups.append(group)
                if any(len(group) != len(groups[0]) for group in groups):
                    raise ValueError('크기가 다른 항목 이동은 안전하게 저장할 수 없습니다.')
                for index, group in enumerate(groups):
                    desired = groups[ids_a.index(ids_b[index])]
                    for (start, end, _), (_, _, line) in zip(group, desired):
                        edits.append((start, end, line))
                return
            for av, bv in zip(a.value, b.value):
                visit(av, bv)
    visit(old, new)
    for start, end, replacement in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
        source = source[:start] + replacement + source[end:]
    if yaml.safe_load(source) != yaml.safe_load(target):
        raise ValueError('주석 보존 결과 검증에 실패했습니다.')
    return source


def project_omitted_defaults(source, baseline, target):
    """원문에 없고 변하지 않은 기본 필드만 대상에서 제거한다."""
    raw, old, new = map(yaml.safe_load, (source, baseline, target))

    def project(original, previous, desired):
        if isinstance(original, dict) and isinstance(previous, dict) and isinstance(desired, dict):
            result = {}
            for key, value in desired.items():
                if key not in original and key in previous and value == previous[key]:
                    continue
                result[key] = project(original[key], previous[key], value) if key in original and key in previous else value
            return result
        if isinstance(original, list) and isinstance(previous, list) and isinstance(desired, list):
            if len(original) == len(previous) == len(desired):
                return [project(x, y, z) for x, y, z in zip(original, previous, desired)]
        return desired

    return yaml.safe_dump(project(raw, old, new), allow_unicode=True, sort_keys=False)


def reject_comment_loss(jobs):
    for path, data in jobs:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            continue
        if raw == data:
            continue
        source = decode_yaml(raw).text
        positions = comment_positions(source)
        if not positions:
            continue
        result = decode_yaml(data).text
        end = source.find('\n', positions[-1])
        end = len(source) if end < 0 else end + 1
        # 동일한 파일 머리말에만 주석이 있는 경우 그대로 유지된다.
        prefix = source[:end]
        if (all(not line.strip() or line.lstrip().startswith('#') for line in prefix.splitlines())
                and result.startswith(prefix) and comment_positions(result) == positions):
            continue
        raise ValueError(f'주석이 있는 원본은 구조화 저장 시 주석 손실을 막기 위해 저장할 수 없습니다: {path}')
