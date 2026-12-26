"""The renderer resume uses the installed native release's config serializer."""
from dataclasses import asdict, dataclass, field
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / 'qa' / 'qa_graphics.py'
spec = importlib.util.spec_from_file_location('graphics_config_compat', path)
graphics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(graphics)


@dataclass(frozen=True)
class Config:
    instance_name: str
    instance_id: str
    cpus: float = 4.0
    nested: dict = field(default_factory=lambda: {'mode': 'default'})


class ConfigCompatibilityTests(unittest.TestCase):
    def modules(self, serializer=None):
        package = types.ModuleType('xenoid')
        package.__path__ = []
        config = types.ModuleType('xenoid.config')
        config.load_config = lambda context: Config('phone-2', 'same-instance')
        if serializer is not None:
            config.config_dict = serializer
        package.config = config
        convergence = types.ModuleType('xenoid.convergence')
        for name in ('ConvergenceExecutor', 'ConvergenceJournal', 'ConvergencePlan',
                     '_input_identity_digest', '_refine_component_actions'):
            setattr(convergence, name, object())
        util = types.ModuleType('xenoid.util')
        util.command_timeout = object()
        return {'xenoid': package, 'xenoid.config': config,
                'xenoid.convergence': convergence, 'xenoid.util': util}

    def test_modern_release_keeps_its_native_serializer(self):
        serializer = lambda cfg: {'native': cfg.instance_id}
        modules = self.modules(serializer)
        with patch.dict(sys.modules, modules):
            api = graphics.resume_api()
        self.assertIs(api[5], serializer)
        self.assertEqual(api[5](Config('phone-2', 'same-instance')), {'native': 'same-instance'})

    def test_legacy_release_uses_full_dataclass_contract(self):
        modules = self.modules()
        with patch.dict(sys.modules, modules):
            api = graphics.resume_api()
        config = Config('phone-2', 'same-instance')
        self.assertIs(api[5], asdict)
        self.assertEqual(api[5](config), {'instance_name': 'phone-2',
                                        'instance_id': 'same-instance', 'cpus': 4.0,
                                        'nested': {'mode': 'default'}})
        self.assertIsNot(api[5](config)['nested'], config.nested)

    def test_legacy_adapter_does_not_replace_other_native_api_objects(self):
        modules = self.modules()
        with patch.dict(sys.modules, modules):
            api = graphics.resume_api()
        convergence = modules['xenoid.convergence']
        self.assertEqual(api[:4], tuple(getattr(convergence, name) for name in
            ('ConvergenceExecutor', 'ConvergenceJournal', 'ConvergencePlan', '_input_identity_digest')))
        self.assertIs(api[4], modules['xenoid.config'].load_config)
        self.assertIs(api[6], modules['xenoid.util'].command_timeout)
        self.assertIs(api[7], convergence._refine_component_actions)

    def test_missing_native_load_config_remains_an_error(self):
        modules = self.modules()
        del modules['xenoid.config'].load_config
        with patch.dict(sys.modules, modules), self.assertRaises(AttributeError):
            graphics.resume_api()

    def test_missing_native_refinement_remains_an_error(self):
        modules = self.modules()
        del modules['xenoid.convergence']._refine_component_actions
        with patch.dict(sys.modules, modules), self.assertRaises(ImportError):
            graphics.resume_api()

    def test_native_serializer_failure_is_not_replaced_by_legacy_fallback(self):
        def serializer(cfg):
            raise ValueError('native config is not valid')
        with patch.dict(sys.modules, self.modules(serializer)):
            api = graphics.resume_api()
        with self.assertRaisesRegex(ValueError, 'native config is not valid'):
            api[5](Config('phone-2', 'same-instance'))


if __name__ == '__main__':
    unittest.main()
