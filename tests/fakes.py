"""共享测试假件：FakeCli / FakeRepo / Base 实测形态样本（复刻 2026-12-22 Base 实读）。"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from scripts.common import config
from scripts.common.base_repo import BaseRepo, BaseRepoError

MAPPING = config.load_mapping()
CONFIG = config.load_config()

TABLE_COLUMNS = {
    "商品资料": [
        "资料性质", "来源SHA256", "商品名称", "草稿状态", "待确认数", "来源版本", "本款全尺码JSON",
        "源叶子类目", "批次", "款式键", "类目", "SKU组合JSON", "原始资料", "草稿ID", "已确认", "主图来源",
        "本款全颜色JSON", "标题", "多色Logo合成图", "耗时秒", "资料负责人", "缺项数", "商品细节图",
        "单色Logo产品合成图", "资料状态", "阻塞原因", "图片待补说明", "字段差异摘要", "执行运营",
        "模特信息与尺码图", "源事实JSON", "收集完成",
    ],
    "款字段表": ["必填", "款", "状态", "值", "来源", "字段键", "证据", "置信度", "字段名"],
    "SKU图片明细": ["商品编码", "颜色", "尺码", "SKU原始图片", "SKU图片说明", "关联商品"],
    "素材原件": [
        "图片用途", "通用素材启用", "素材键", "宽度", "重复素材说明", "来源证据", "关联商品", "适用条件JSON",
        "用途", "审核状态", "原件", "素材作用域", "高度", "内容SHA256", "确认顺序",
    ],
    "草稿实验流水": [
        "草稿URL", "阶段耗时JSON", "关联商品", "店铺", "草稿ID", "操作负责人", "待补数", "身份键", "输入Hash",
        "流水键", "状态", "平台默认JSON", "核对结果JSON", "叶子类目", "技术证据", "计划Hash",
    ],
    "批次表": ["目标店铺", "执行运营", "批次号"],
    "部署信息": ["提示词写法", "记录时间", "Base ID", "Base链接", "操作员"],
    "平台字段字典": [
        "允许自定义", "采集状态", "必填条件JSON", "字典版本", "适用店铺", "单位", "证据URL", "字段键", "字段身份",
        "控件类型", "依赖字段JSON", "叶子类目", "平台字段名", "页面模式",
    ],
    "平台选项字典": [
        "所属平台字段", "核验状态", "禁用", "上下文JSON", "父级路径", "平台选项身份", "字典版本", "选项来源",
        "证据URL", "选项记录键", "显示名称",
    ],
    "字段填写规则": [
        "业务已确认", "范围级别", "配置指纹", "状态", "引擎配置JSON", "关联平台字段", "技术已核验",
        "生效范围键", "修订依据", "解释器已校验", "适用店铺", "目标字段键", "规则编号", "版本",
    ],
    "规则候选": [
        "回归证据", "版本", "确认时间", "依赖Hash", "映射JSON", "状态", "业务已确认", "适用范围与例外",
        "技术已核验", "确认原文", "规则内容JSON", "确认来源", "叶子类目", "候选依据", "审核人", "字段键",
        "批准Hash", "关联商品", "店铺", "目标值与ID JSON", "规则作用域", "原值", "候选键", "关联观察",
    ],
    "规则缺口补料": [
        "关联流水", "源单元格原值", "补充说明", "补充答案", "证据附件", "字段键", "缺口编号", "关联商品",
        "关联观察", "缺口类型", "状态", "草稿影响", "来源证据", "补料负责人",
    ],
    "现场字段观察": [
        "字段名称", "观察完整性", "叶子类目", "观察键", "证据Hash", "选项与ID JSON", "控件类型",
        "依赖上下文JSON", "店铺", "单位", "来源URL", "保存影响", "验证层级", "页面阶段", "观察时间",
        "关联流水", "字段键",
    ],
}

_EN_TO_CN = {
    "products": "商品资料",
    "field_rows": "款字段表",
    "skus": "SKU图片明细",
    "assets": "素材原件",
    "runs": "草稿实验流水",
    "batches": "批次表",
    "deploy": "部署信息",
    "platform_fields": "平台字段字典",
    "platform_options": "平台选项字典",
    "field_rules": "字段填写规则",
    "rule_candidates": "规则候选",
    "rule_gaps": "规则缺口补料",
    "observations": "现场字段观察",
}


class FakeCli:
    """三种形态：handler(method, path, data)；dict 路由 {(method, path): callable|value}；calls 记录。"""

    def __init__(self, responses=None, handler=None):
        if callable(responses) and handler is None:
            handler, responses = responses, None
        self._responses = responses
        self._handler = handler
        self.calls: list[tuple[str, str, dict]] = []
        self._auth = {"authorized": True, "kind": "authorized", "expires_at": "2026-12-24T14:18:11Z"}

    def auth_status(self) -> dict:
        return dict(self._auth)

    def api(self, method: str, path: str, data: dict | None = None, *, dry_run: bool = False):
        self.calls.append((method, path, data))
        if self._handler is not None:
            return self._handler(method, path, data)
        if self._responses is not None:
            key = (method.upper(), path)
            if key in self._responses:
                value = self._responses[key]
                return value(data) if callable(value) else value
        raise AssertionError(f"FakeCli 未配置路由: {method} {path}")


class FakeRepo:
    """内存 Base：tables 以中文表名为键；支持英文表 key 或中文表名。"""

    def __init__(self, products=None, fields=None, skus=None, runs=None, tables=None, columns=None):
        self.columns = {k: list(v) for k, v in (columns or TABLE_COLUMNS).items()}
        self.tables: dict[str, list[dict]] = {}
        self._seq = 0
        for key, rows in (("商品资料", products), ("款字段表", fields), ("SKU图片明细", skus), ("草稿实验流水", runs)):
            if rows:
                self.tables[key] = [dict(r) for r in rows]
        for name, rows in (tables or {}).items():
            name = _EN_TO_CN.get(name, name)
            self.tables.setdefault(name, [])
            self.tables[name].extend(dict(r) for r in rows)
        for rows in self.tables.values():
            for row in rows:
                self._seq = max(self._seq, _rid_num(row.get("record_id")))

    @staticmethod
    def _cn(table_key: str) -> str:
        return _EN_TO_CN.get(table_key, table_key)

    def list_records(self, table_key: str, filter=None) -> list[dict]:
        return [copy.deepcopy(r) for r in self.tables.get(self._cn(table_key), [])]

    def get_record(self, table_key: str, rid: str) -> dict:
        for row in self.tables.get(self._cn(table_key), []):
            if row.get("record_id") == rid:
                return copy.deepcopy(row)
        raise BaseRepoError(f"记录不存在: {table_key}/{rid}")

    def create_record(self, table_key: str, fields: dict) -> str:
        cn = self._cn(table_key)
        self._seq += 1
        rid = fields.get("record_id") or f"rec{self._seq:04d}"
        row = {"record_id": rid, **copy.deepcopy(fields)}
        self.tables.setdefault(cn, []).append(row)
        return rid

    def update_record(self, table_key: str, rid: str, fields: dict) -> None:
        rows = self.tables.get(self._cn(table_key), [])
        for row in rows:
            if row.get("record_id") == rid:
                row.update(copy.deepcopy(fields))
                return
        raise BaseRepoError(f"更新目标不存在: {table_key}/{rid}")

    def upsert_by(self, table_key: str, match: dict, fields: dict) -> str:
        hits = [r for r in self.list_records(table_key)
                if all(_same(r.get(k), v) for k, v in match.items())]
        if len(hits) > 1:
            raise BaseRepoError(f"{table_key} 业务键重复: {match}")
        if not hits:
            return self.create_record(table_key, {**match, **fields})
        rid = hits[0]["record_id"]
        self.update_record(table_key, rid, {**match, **fields})
        return rid

    def upsert_many(self, table_key: str, match_keys: list[str], items: list[dict], on_event=None) -> list[str]:
        if on_event:
            on_event({"phase": "diff", "table": table_key,
                      "existing": len(self.tables.get(self._cn(table_key), [])),
                      "total": len(items), "create": len(items), "update": 0})
        return [self.upsert_by(table_key, {k: it.get(k) for k in match_keys}, it) for it in items]

    def list_fields(self, table_key: str) -> list[dict]:
        return [{"id": f"fld{self._cn(table_key)}{i}", "name": n, "type": "text"}
                for i, n in enumerate(self.columns.get(self._cn(table_key), []))]

    def create_field(self, table_key: str, name: str, field_type: str, options=None) -> None:
        cols = self.columns.setdefault(self._cn(table_key), [])
        if name not in cols:
            cols.append(name)


def _rid_num(rid) -> int:
    if isinstance(rid, str) and rid.startswith("rec") and rid[3:].isdigit():
        return int(rid[3:])
    return 0


def _same(got, want) -> bool:
    if isinstance(got, list) and len(got) == 1 and isinstance(got[0], str) and isinstance(want, str):
        got = got[0]
    return got == want


# ---------------- 实测形态样本 ----------------

_MAIN_URLS = [
    "https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_ec6a06de3c99b55d1939fd6c493f6c12_sx_175405_www2000-2000",
    "https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_73e24a391824f69b3f3d97a27b9dc455_sx_370488_www1200-1200",
    "https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_38393ffccafaf3d70780671dee03cf77_sx_107613_www1000-1000",
]
_MAIN_34 = "https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_2c481e9401bc7d42efa1d59591e2368e_sx_275209_www2000-2666"
_DETAIL_URLS = [f"https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_detail{i}_sx_100_www1000-1000" for i in range(11)]
_WASH_URL = "https://p3-aio.ecombdimg.com/obj/ecom-shop-material/jpeg_m_bcff81c5f48b412fffe61d5550206f10_sx_269615_www1200-1200"

_FMT = {
    "1343": [{"Value": 0, "Name": "秋冬", "PropertyId": 1343, "PropertyName": "适用季节", "diy_type": 1, "measure_info": None}],
    "2549": [{"Value": 0, "Name": "棉65% 涤纶30% 氨纶5%", "PropertyId": 2549, "PropertyName": "里料材质成分含量", "diy_type": 0, "measure_info": None}],
    "2592": [{"Value": 196248, "Name": "休闲风", "PropertyId": 2592, "PropertyName": "风格", "diy_type": 0, "measure_info": None}],
    "3171": [{"Value": 0, "Name": "wt26101392", "PropertyId": 3171, "PropertyName": "货号", "diy_type": 0, "measure_info": None}],
    "660": [{"Value": 12345, "Name": "微弹力", "PropertyId": 660, "PropertyName": "弹力", "diy_type": 0, "measure_info": None}],
    "784": [
        {"Value": 25708, "Name": "涤纶", "PropertyId": 784, "PropertyName": "里料材质", "diy_type": 0, "measure_info": None},
        {"Value": 678071, "Name": "聚氨酯弹性纤维（氨纶）", "PropertyId": 784, "PropertyName": "里料材质", "diy_type": 0, "measure_info": None},
        {"Value": 19165, "Name": "棉", "PropertyId": 784, "PropertyName": "里料材质", "diy_type": 0, "measure_info": None},
    ],
    "785": [
        {"Value": 0, "Name": "棉44.6%", "PropertyId": 785, "PropertyName": "面料材质", "diy_type": 1,
         "measure_info": {"template_id": 873, "values": [
             {"module_id": 1854, "value": "棉", "unit_id": 0, "unit_name": "", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0},
             {"module_id": 1855, "value": "44.6", "unit_id": 15, "unit_name": "%", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0}]}},
        {"Value": 0, "Name": "低弹丝55.4%", "PropertyId": 785, "PropertyName": "面料材质", "diy_type": 1,
         "measure_info": {"template_id": 873, "values": [
             {"module_id": 1854, "value": "低弹丝", "unit_id": 0, "unit_name": "", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0},
             {"module_id": 1855, "value": "55.4", "unit_id": 15, "unit_name": "%", "prefix": "", "suffix": "", "prefix_id": 0, "suffix_id": 0, "value_id": 0}]}},
    ],
}


def sample_detail(**overrides) -> dict:
    desc = '<p>' + "".join(f'<img src="{u}" style="max-width:100%;"/>' for u in _DETAIL_URLS) + "</p>"
    detail = {
        "product_id": "3860049392476226009",
        "name": "曲阳 ANGE SUNNY 【宋妍霏同款 低弹丝火柴人刺绣卫衣】",
        "name_prefix": None,
        "name_suffix": None,
        "use_brand_name": None,
        "standard_brand_id": 1054236641,
        "size_info_template_id": 7720105927739654426,
        "freight_id": 0,
        "delivery_delay_day": 2,
        "status": 0,
        "check_status": 1,
        "draft_status": 1,
        "pic": list(_MAIN_URLS),
        "main_pic_3_4": [_MAIN_34],
        "main_image_three_to_four": json.dumps([_MAIN_34]),
        "white_back_ground_pic_url": _MAIN_URLS[0],
        "description": desc,
        "product_format_new": json.dumps(_FMT, ensure_ascii=False),
        "spec_prices": [
            {"sku_id": 3402540310843429, "price": 9999900, "stock_num": 0, "code": "wt2610139201", "outer_sku_id": "",
             "spec_detail_ids": [1884791487421452, 1884791487421484],
             "sell_properties": [
                 {"perperty_id": 2752, "property_name": "颜色分类", "value_name": "蓝色", "value_id": 25121, "remark": ""},
                 {"perperty_id": 4704, "property_name": "尺码大小", "value_name": "XS", "value_id": 21011, "remark": "80-95斤 卡码往小拍"}]},
            {"sku_id": 3402540310843685, "price": 9999900, "stock_num": 0, "code": "wt2610139202", "outer_sku_id": "",
             "spec_detail_ids": [1884791487421452, 1884791487421485],
             "sell_properties": [
                 {"perperty_id": 2752, "property_name": "颜色分类", "value_name": "蓝色", "value_id": 25121, "remark": ""},
                 {"perperty_id": 4704, "property_name": "尺码大小", "value_name": "S", "value_id": 21012, "remark": "95-105斤 卡码往小拍"}]},
            {"sku_id": 3402540310843941, "price": 9999900, "stock_num": 0, "code": "wt2610139203", "outer_sku_id": "",
             "spec_detail_ids": [1884791487421452, 1884791487421486],
             "sell_properties": [
                 {"perperty_id": 2752, "property_name": "颜色分类", "value_name": "蓝色", "value_id": 25121, "remark": ""},
                 {"perperty_id": 4704, "property_name": "尺码大小", "value_name": "M", "value_id": 21013, "remark": "105-115斤 卡码往小拍"}]},
            {"sku_id": 3402540310844197, "price": 9999900, "stock_num": 0, "code": "wt2610139204", "outer_sku_id": "",
             "spec_detail_ids": [1884791487421452, 1884791487421487],
             "sell_properties": [
                 {"perperty_id": 2752, "property_name": "颜色分类", "value_name": "蓝色", "value_id": 25121, "remark": ""},
                 {"perperty_id": 4704, "property_name": "尺码大小", "value_name": "L", "value_id": 21014, "remark": "115-130斤 卡码往小拍"}]},
        ],
        "property_pics": None,
        "category_property_pics": None,
        "update_time": "2026-12-17T11:13:54+08:00",
    }
    detail.update(overrides)
    return detail


def _prop(pid, name, ptype, *, required=False, diy=0, options=None, multi_max=0, measure_templates=None, pic_req=False):
    return {
        "property_id": pid, "property_name": name, "type": ptype, "required": 1 if required else 0,
        "diy_type": diy, "options": options or [], "multi_select_max": multi_max,
        "measure_templates": measure_templates or [], "category_id": 1000003351, "cid": 1000003351,
        "property_pic_rule": {"available": pic_req, "required": pic_req},
    }


def _opt(vid, name):
    return {"value_id": vid, "name": name, "value": str(vid)}


_MEASURE_TPL_785 = [{
    "template_id": 873,
    "value_modules": [
        {"module_id": 1854, "input_type": "enum_diy", "value_required": True},
        {"module_id": 1855, "input_type": "number", "value_required": True},
    ],
}]

_FMT_785_LOCAL = _FMT["785"]

SCHEMA_RESPONSE = {
    "tpl_type": 0,
    "data": [
        _prop(1687, "品牌", "select", required=True),
        _prop(3171, "货号", "text"),
        _prop(785, "面料材质", "multi_value_measure", required=True, diy=1, measure_templates=_MEASURE_TPL_785, pic_req=True),
        _prop(2549, "里料材质成分含量", "text"),
        _prop(784, "里料材质", "multi_select", diy=0, multi_max=5,
              options=[_opt(25708, "涤纶"), _opt(678071, "聚氨酯弹性纤维（氨纶）"), _opt(19165, "棉")]),
        _prop(660, "弹力", "select", diy=0, options=[_opt(12345, "微弹力"), _opt(12346, "无弹")]),
        _prop(1869, "图案", "multi_select", diy=1, multi_max=5, options=[_opt(9001, "卡通动漫")]),
        _prop(1766, "流行元素", "multi_select", diy=0, multi_max=5, options=[_opt(9002, "绣花")]),
        _prop(810, "功能", "multi_select", diy=1, multi_max=5, options=[_opt(9003, "保暖")]),
        _prop(2707, "安全等级", "select", diy=0, options=[_opt(9004, "A类")]),
        _prop(5820, "是否加大码", "select", diy=0, options=[_opt(9005, "否")]),
        _prop(2909, "下摆设计", "select", diy=0, options=[_opt(9006, "罗纹下摆")]),
        _prop(5894, "是否含填充物", "select", diy=0, options=[_opt(9007, "无填充物")]),
        _prop(3989, "辅料材质", "multi_select", diy=0, multi_max=5, options=[_opt(9008, "树脂")]),
    ],
}

RULE_RESPONSE = {
    "recommend_name_rule": {"satisfy_prefix": False, "property_ids": [], "title_limit_rule": {"min_length": "15", "max_length": "60"}},
    "product_spec_rule": {
        "required_spec_details": [
            {"sell_property_name": "颜色分类", "support_diy": True,
             "property_values": [{"sell_property_value_name": "蓝色"}]},
            {"sell_property_name": "尺码大小", "support_diy": True,
             "property_values": [{"sell_property_value_name": "XS"}, {"sell_property_value_name": "S"},
                                 {"sell_property_value_name": "M"}, {"sell_property_value_name": "L"}]},
        ],
        "max_spec_num_limit": 3, "spec_combination_limit": 450, "spec_single_limit": 200,
    },
    "fulfillment_rule": {"normal_rule": {"delay_options": [9999, 1, 2]}},
    "component_template_rule": {
        "support_template_sub_type": "clothing",
        "size_dimensions": {
            "useful_dimensions": ["身高(cm)", "体重(斤)", "衣长(cm)", "胸围(cm)", "肩宽(cm)", "袖长(cm)"],
            "other_dimensions": ["腰围(cm)"],
        },
    },
}

SAMPLE_SCHEMA = SCHEMA_RESPONSE["data"]
SAMPLE_RULE = RULE_RESPONSE

SHOPCAT_TREE = {
    0: [{"id": 1000003282, "name": "服装", "is_leaf": False, "enable": True}],
    1000003282: [{"id": 1000003285, "name": "女装", "is_leaf": False, "enable": True}],
    1000003285: [
        {"id": 1000003351, "name": "卫衣", "is_leaf": True, "enable": True},
        {"id": 1000003331, "name": "夹克", "is_leaf": True, "enable": True},
    ],
}

FREIGHT_RESPONSE = {"Count": 1, "List": [{"template": {"id": 0}}]}


def _rule_cli() -> FakeCli:
    return FakeCli({
        ("POST", "/shop/getShopCategory"): lambda d: SHOPCAT_TREE.get(d["cid"], []),
        ("POST", "/product/getCatePropertyV2"): lambda d: SCHEMA_RESPONSE,
        ("POST", "/product/getProductUpdateRule"): lambda d: RULE_RESPONSE,
        ("GET", "/freightTemplate/list"): lambda d: FREIGHT_RESPONSE,
    })
