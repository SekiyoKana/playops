"""Read-only validation against the target PlayOps project's actual parser."""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('adapter', type=Path)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--plan', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.project.resolve() / 'src'))
    from slg_agent.config import load_adapter
    from slg_agent.runner import select_tasks
    try:
        adapter = load_adapter(args.adapter)
        if adapter.id in {'demo_slg', 'android_manual'} or adapter.package.startswith('com.example.'):
            raise ValueError('正式生成配置不能使用系统保留 ID 或示例包名')
        if any(selector.kind == 'demo' for selector in adapter.selectors.values()):
            raise ValueError('正式生成配置不能使用 demo 识别条件')
        result = dict(status='已通过结构校验', device_validation='未进行设备验证', id=adapter.id,
                      platform=adapter.platform, package=adapter.package,
                      tasks=[task.id for task in adapter.tasks], selectors=len(adapter.selectors))
        if args.plan:
            plan = json.loads(args.plan.read_text(encoding='utf-8'))
            chosen = plan.get('tasks') if isinstance(plan, dict) else None
            if not isinstance(chosen, list) or any(not isinstance(key, str) for key in chosen):
                raise ValueError('计划必须为 {"tasks":["已定义任务ID"]}')
            if len(chosen) != len(set(chosen)):
                raise ValueError('计划含有重复任务 ID')
            result['execution_order'] = [task.id for task in select_tasks(adapter, chosen)]
        print(json.dumps(result, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(status='校验失败', error=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
