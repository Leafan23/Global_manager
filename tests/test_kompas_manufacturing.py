import unittest
from types import SimpleNamespace

from integrations.kompas.manufacturing import _first_active_feature, suggest_manufacturing_method


class KompasManufacturingTests(unittest.TestCase):
    def test_requires_matching_material_and_first_feature(self):
        rules = {(" Сталь  20", "Выдавливание"): "Обработка",
                 ("Латунь", "Выдавливание"): "Другой способ"}
        self.assertEqual(suggest_manufacturing_method("СТАЛЬ 20", "выдавливание ", rules), "Обработка")
        self.assertEqual(suggest_manufacturing_method("Сталь 20", "Вращение", rules), "")
        self.assertEqual(suggest_manufacturing_method("", "Выдавливание", rules), "")

    def test_ignores_sketches_and_inactive_features(self):
        def feature(label, order, *, active=True, bodies=()):
            return SimpleNamespace(Label=label, Name=label, OrderNumber=order, Excluded=not active,
                                   IsRollBacked=False, Valid=True, bodies=bodies)

        features = [feature("Второе", 4, bodies=(1,)), feature("Эскиз", 1),
                    feature("Исключено", 2, active=False, bodies=(1,)),
                    feature("Первое", 3, bodies=(1,))]
        self.assertEqual(_first_active_feature(features, lambda item: item.bodies), "Первое")
