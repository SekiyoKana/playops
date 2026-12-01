"""Run local dashboard entry ablation with a fixed planner and disposable state."""
import argparse
import tempfile
from pathlib import Path

import uvicorn
from fastapi.responses import Response

from slg_agent.android_plugin import AndroidPlugin
from slg_agent.web import create_app

CASES = {
    'baseline': '',
    'without-plan-suggestion': '[data-plan-tasks]',
    'without-goal-suggestions': '[data-goal]',
    'without-memory-summary': '.chat-memory-strip',
    'without-telemetry-status': '#capture-state,#stream-age',
    'without-task-navigation': '[data-nav="tasks"]',
}


class FixedPlanner:
    def plan(self, adapter, goal):
        return [adapter.tasks[0].id] if adapter.tasks else []


def build_app(root, runtime):
    app = create_app(root, runtime, android_plugin=AndroidPlugin(runtime / 'android-plugin'))
    platform = app.state.platform
    platform.settings['model'] = {'base_url': 'http://127.0.0.1:9/v1', 'name': '消融测试固定模型'}
    platform.planner_model_factory = lambda: FixedPlanner()
    original = next(route.endpoint for route in app.routes if getattr(route, 'path', None) == '/')

    @app.get('/review/{case}')
    def review(case: str):
        if case not in CASES:
            return Response('Unknown case', status_code=404)
        html = original().body.decode()
        style = f'<style>{CASES[case]}{{display:none!important}}</style>' if CASES[case] else ''
        html = html.replace('</head>', style + '</head>')
        html = html.replace('<title>PLAYOPS · 游戏工作台</title>', f'<title>消融测试 · {case}</title>')
        return Response(html, media_type='text/html', headers={'Cache-Control': 'no-store'})
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8877)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='playops-ablation-') as folder:
        app = build_app(Path(__file__).resolve().parents[1], Path(folder))
        uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
