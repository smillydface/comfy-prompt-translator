# -*- coding: utf-8 -*-
'''ComfyUI 离线中文→英文提示词翻译器
纯本地规则/词典引擎：内置 ComfyUI 领域双语词典，最长匹配翻译；可选本机 Ollama 大模型增强。
无任何审核、无内容过滤，文本不出本机。

用法：
  python translator.py                           # 启动本地网页 http://127.0.0.1:8000
  python translator.py --no-open                 # 启动网页服务但不自动打开浏览器
  python translator.py --port 8765               # 指定端口
  python translator.py --text '一个女孩，长发'      # 命令行直接翻译
  python translator.py --text '...' --llm        # 本机 Ollama 运行时用本地大模型
  python translator.py --unload                  # 立即卸载本地模型，释放显存/内存
  python translator.py --text '...' --negative 'lowres, blurry'   # 自定义负面提示词

网页里的图片/视频反推与出图，统一走本服务的 /comfy/* 同源反向代理访问本机 ComfyUI
（默认 127.0.0.1:8188），因此不需要修改 ComfyUI 的跨域设置。'''

import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request as UrlRequest, urlopen

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
USER_DICT_PATH = os.path.join(BASE_DIR, 'dict_user.txt')
CONFIG_PATH = os.path.join(BASE_DIR, 'config.json')

# 本机 ComfyUI 默认地址；/comfy/* 由本服务同源反向代理过去，避免跨端口请求被 403。
COMFY_BASE = 'http://127.0.0.1:8188'
COMFY_PREFIX = '/comfy/'
COMFY_TIMEOUT = 120

# 本机 Ollama 默认地址：翻译增强与「小说 → 分镜」都走这里。
OLLAMA_BASE = 'http://127.0.0.1:11434'

STORYBOARD_PROMPT = '''你是资深影视分镜师。把下面这段小说文本拆成 3–6 个分镜镜头，每个镜头用于文生视频模型生成 2–4 秒的片段。

要求：
1. 只输出 JSON，不得有任何解释、前后缀或 Markdown 代码块。
2. 顶层输出 {"shots": [...]}，数组长度 3–6。
3. 每个镜头对象字段齐全：
   - scene：场景与环境（中文）
   - characters：出场人物（中文）
   - action：动作与情节（中文）
   - shot：镜头语言，如 特写/中景/远景/俯拍/跟拍（中文）
   - duration：时长，2–4 的整数（秒）
   - zh_prompt：中文画面提示词，可直接用于绘图/生视频
   - en_positive：英文正向提示词，英文逗号分隔的标签
   - en_negative：英文负向提示词，英文逗号分隔的标签，必须包含 blurry、low quality、static、watermark
4. 镜头按原文顺序排列，覆盖整段文本的主要情节。

小说文本：
'''

DEFAULT_NEGATIVE = (
    'lowres, bad anatomy, bad hands, extra fingers, fewer fingers, missing fingers, '
    'extra limbs, fused fingers, malformed hands, poorly drawn face, bad face, '
    'disfigured, deformed, mutated, cropped, out of frame, worst quality, low quality, '
    'normal quality, jpeg artifacts, signature, watermark, username, text, error, blurry, duplicate'
)

BUILTIN_DICT = [
    # ---- 常用引导词（翻译时省略） ----
    ('请帮我画一个', ''),
    ('请画一个', ''),
    ('帮我画一个', ''),
    ('画一张', ''),
    ('画一幅', ''),
    ('画一个', ''),
    ('画', ''),
    ('我想要一张', ''),
    ('我想要', ''),
    ('我想', ''),
    ('请帮我', ''),
    ('帮我', ''),
    ('请', ''),
    ('生成', ''),
    ('绘制', ''),
    ('一张', ''),
    ('一幅', ''),
    ('图片', ''),
    ('图像', ''),
    ('是', ''),
    ('都', ''),
    ('就', ''),
    # ---- 数量 / 连接 ----
    ('一个', ''),
    ('一名', 'a'),
    ('一位', 'a'),
    ('一只', 'a'),
    ('一条', 'a'),
    ('一头', 'a'),
    ('两个', 'two'),
    ('三个', 'three'),
    ('四个', 'four'),
    ('五个', 'five'),
    ('几个', 'several'),
    ('一群', 'a group of'),
    ('一对', 'a pair of'),
    ('许多', 'many'),
    ('无数', 'countless'),
    ('独自', 'alone'),
    ('单人', 'solo'),
    ('合影', 'group photo'),
    ('和', 'and'),
    ('与', 'and'),
    ('以及', 'and'),
    ('还有', 'and'),
    ('带', 'with'),
    ('带着', 'with'),
    ('带有', 'with'),
    ('在', 'in'),
    ('很', 'very'),
    ('非常', 'very'),
    ('十分', 'very'),
    ('特别', 'especially'),
    ('极其', 'extremely'),
    ('略微', 'slightly'),
    ('稍微', 'slightly'),
    ('一点', 'a little'),
    ('微微', 'slightly'),
    ('超级', 'super'),
    ('无比', 'incredibly'),
    ('超', 'ultra'),
    ('充满', 'full of'),
    ('布满', 'covered with'),
    ('装饰', 'decorated with'),
    ('点缀', 'adorned with'),
    ('周围', 'surrounded by'),
    ('旁边', 'next to'),
    ('没有', 'without'),
    ('无', 'no'),
    ('不要', 'no'),
    # ---- 画质 / 摄影 ----
    ('杰作', 'masterpiece'),
    ('最佳质量', 'best quality'),
    ('最高质量', 'best quality'),
    ('最高画质', 'best quality'),
    ('超精细', 'ultra-detailed'),
    ('极致细节', 'insane level of detail'),
    ('高细节', 'highly detailed'),
    ('细节丰富', 'intricate details'),
    ('细节', 'details'),
    ('高清', 'high resolution'),
    ('超高清', 'ultra high resolution'),
    ('锐利', 'sharp focus'),
    ('清晰', 'sharp'),
    ('高对比度', 'high contrast'),
    ('专业级', 'professional'),
    ('获奖作品', 'award-winning'),
    ('电影级', 'cinematic'),
    ('电影感', 'cinematic'),
    ('电影级光照', 'cinematic lighting'),
    ('电影级灯光', 'cinematic lighting'),
    ('戏剧性光影', 'dramatic lighting'),
    ('光影', 'light and shadow'),
    ('光影交错', 'interplay of light and shadow'),
    ('体积光', 'volumetric lighting'),
    ('丁达尔效应', 'tyndall effect'),
    ('景深', 'depth of field'),
    ('浅景深', 'shallow depth of field'),
    ('背景虚化', 'bokeh'),
    ('焦外成像', 'bokeh'),
    ('柔焦', 'soft focus'),
    ('细腻', 'fine texture'),
    ('质感', 'texture'),
    ('材质纹理', 'material texture'),
    ('皮肤纹理', 'skin texture'),
    ('发丝细节', 'detailed hair strands'),
    ('胶片颗粒', 'film grain'),
    ('复古胶片', 'vintage film'),
    ('宝丽来', 'polaroid'),
    ('胶片相机', 'film camera'),
    ('单反', 'DSLR photo'),
    ('长焦镜头', 'telephoto lens'),
    ('大光圈', 'wide aperture'),
    # ---- 视角 / 镜头 ----
    ('特写', 'close-up'),
    ('特写镜头', 'close-up shot'),
    ('大头照', 'headshot'),
    ('半身像', 'half body'),
    ('半身照', 'half body shot'),
    ('全身照', 'full body shot'),
    ('全身', 'full body'),
    ('广角', 'wide angle'),
    ('广角镜头', 'wide angle lens'),
    ('俯视', 'from above'),
    ('俯拍', 'from above'),
    ('仰视', 'from below'),
    ('仰拍', 'from below'),
    ('平视', 'eye level'),
    ('低角度', 'low angle'),
    ('高角度', 'high angle'),
    ('侧面', 'side view'),
    ('侧脸', 'profile'),
    ('正面', 'front view'),
    ('背影', 'from behind'),
    ('背面', 'from behind'),
    ('鸟瞰', 'birds-eye view'),
    ('航拍', 'aerial shot'),
    ('对称构图', 'symmetrical composition'),
    ('居中构图', 'centered composition'),
    ('三分法', 'rule of thirds'),
    ('肖像', 'portrait'),
    ('中景', 'medium shot'),
    ('远景', 'long shot'),
    ('大远景', 'extreme long shot'),
    ('荷兰角', 'dutch angle'),
    ('鱼眼', 'fisheye'),
    ('微距', 'macro'),
    ('俯瞰', 'overhead view'),
    # ---- 画风 / 风格 ----
    ('写实', 'photorealistic'),
    ('超写实', 'hyperrealistic'),
    ('照片级', 'photorealistic'),
    ('动漫风格', 'anime style'),
    ('动漫', 'anime style'),
    ('二次元', 'anime style'),
    ('卡通', 'cartoon'),
    ('卡通渲染', 'toon shading'),
    ('赛璐璐', 'cel shading'),
    ('吉卜力风格', 'ghibli style'),
    ('宫崎骏风格', 'hayao miyazaki style'),
    ('新海诚风格', 'makoto shinkai style'),
    ('皮克斯风格', 'pixar style'),
    ('迪士尼风格', 'disney style'),
    ('油画', 'oil painting'),
    ('水彩', 'watercolor'),
    ('水彩画', 'watercolor painting'),
    ('素描', 'sketch'),
    ('铅笔画', 'pencil drawing'),
    ('水墨画', 'ink wash painting'),
    ('水墨风', 'ink wash painting style'),
    ('国风', 'chinese traditional style'),
    ('中国风', 'chinese style'),
    ('赛博朋克', 'cyberpunk'),
    ('蒸汽朋克', 'steampunk'),
    ('废土', 'post-apocalyptic'),
    ('末日风', 'post-apocalyptic'),
    ('奇幻', 'fantasy'),
    ('魔幻', 'fantasy'),
    ('科幻', 'sci-fi'),
    ('科幻感', 'sci-fi atmosphere'),
    ('哥特', 'gothic'),
    ('极简', 'minimalist'),
    ('复古', 'retro'),
    ('怀旧', 'vintage'),
    ('像素风', 'pixel art'),
    ('低多边形', 'low poly'),
    ('3D渲染', '3d render'),
    ('三维渲染', '3d render'),
    ('厚涂', 'thick paint'),
    ('平涂', 'flat color'),
    ('梵高风格', 'van gogh style'),
    ('莫奈风格', 'monet style'),
    ('印象派', 'impressionism'),
    ('巴洛克', 'baroque'),
    ('洛可可', 'rococo'),
    ('浮世绘', 'ukiyo-e'),
    ('折纸风', 'origami style'),
    ('剪纸风', 'paper cutout'),
    ('黏土风', 'claymation'),
    ('黏土动画', 'claymation style'),
    ('波普艺术', 'pop art'),
    ('蒸汽波', 'vaporwave'),
    ('抽象', 'abstract'),
    ('超现实', 'surreal'),
    ('暗黑风', 'dark style'),
    ('小清新', 'fresh aesthetic'),
    ('治愈系', 'healing style'),
    ('唯美', 'aesthetic'),
    ('插画', 'illustration'),
    ('儿童绘本', 'childrens book illustration'),
    ('概念艺术', 'concept art'),
    ('艺术海报', 'art poster'),
    # ---- 人物 ----
    ('女孩', 'girl'),
    ('男孩', 'boy'),
    ('女人', 'woman'),
    ('男人', 'man'),
    ('少女', 'young girl'),
    ('少年', 'young boy'),
    ('小女孩', 'little girl'),
    ('小男孩', 'little boy'),
    ('老奶奶', 'old woman'),
    ('老爷爷', 'old man'),
    ('婴儿', 'baby'),
    ('孩子', 'child'),
    ('儿童', 'child'),
    ('双胞胎', 'twins'),
    ('女学生', 'schoolgirl'),
    ('男学生', 'schoolboy'),
    ('学生', 'student'),
    ('护士', 'nurse'),
    ('医生', 'doctor'),
    ('警察', 'police officer'),
    ('军人', 'soldier'),
    ('水手', 'sailor'),
    ('海盗', 'pirate'),
    ('侦探', 'detective'),
    ('王子', 'prince'),
    ('公主', 'princess'),
    ('国王', 'king'),
    ('女王', 'queen'),
    ('皇后', 'empress'),
    ('皇帝', 'emperor'),
    ('骑士', 'knight'),
    ('武士', 'samurai'),
    ('忍者', 'ninja'),
    ('巫师', 'wizard'),
    ('女巫', 'witch'),
    ('魔法师', 'mage'),
    ('战士', 'warrior'),
    ('剑客', 'swordsman'),
    ('精灵', 'elf'),
    ('小精灵', 'fairy'),
    ('仙子', 'fairy'),
    ('天使', 'angel'),
    ('恶魔', 'demon'),
    ('吸血鬼', 'vampire'),
    ('僵尸', 'zombie'),
    ('机器人', 'robot'),
    ('机甲', 'mecha'),
    ('外星人', 'alien'),
    ('美人鱼', 'mermaid'),
    ('女神', 'goddess'),
    ('猫娘', 'catgirl'),
    ('猫耳娘', 'cat-eared girl'),
    ('兽人', 'furry'),
    ('半兽人', 'orc'),
    ('龙', 'dragon'),
    ('独角兽', 'unicorn'),
    ('凤凰', 'phoenix'),
    ('狐狸精', 'fox spirit'),
    ('死神', 'grim reaper'),
    ('猎人', 'hunter'),
    ('弓箭手', 'archer'),
    ('法师', 'spellcaster'),
    ('牧师', 'priest'),
    ('修女', 'nun'),
    ('和尚', 'monk'),
    ('空姐', 'flight attendant'),
    ('服务员', 'waitress'),
    ('厨师', 'chef'),
    ('运动员', 'athlete'),
    ('歌手', 'singer'),
    ('舞者', 'dancer'),
    ('模特', 'model'),
    ('新娘', 'bride'),
    ('新郎', 'groom'),
    ('她', 'her'),
    ('他', 'him'),
    ('我', 'me'),
    # ---- 发型 / 发色 ----
    ('长发', 'long hair'),
    ('短发', 'short hair'),
    ('中长发', 'medium hair'),
    ('卷发', 'curly hair'),
    ('大波浪', 'wavy hair'),
    ('波浪发', 'wavy hair'),
    ('直发', 'straight hair'),
    ('双马尾', 'twintails'),
    ('单马尾', 'ponytail'),
    ('马尾', 'ponytail'),
    ('高马尾', 'high ponytail'),
    ('低马尾', 'low ponytail'),
    ('侧马尾', 'side ponytail'),
    ('丸子头', 'hair bun'),
    ('双丸子头', 'double buns'),
    ('麻花辫', 'braided hair'),
    ('辫子', 'braids'),
    ('齐刘海', 'bangs'),
    ('刘海', 'bangs'),
    ('空气刘海', 'see-through bangs'),
    ('盘发', 'updo'),
    ('披肩发', 'shoulder-length hair'),
    ('及腰长发', 'waist-length hair'),
    ('黑发', 'black hair'),
    ('金发', 'blonde hair'),
    ('银发', 'silver hair'),
    ('白发', 'white hair'),
    ('红发', 'red hair'),
    ('粉发', 'pink hair'),
    ('蓝发', 'blue hair'),
    ('紫发', 'purple hair'),
    ('绿发', 'green hair'),
    ('棕发', 'brown hair'),
    ('橙发', 'orange hair'),
    ('双色发', 'two-tone hair'),
    ('渐变发色', 'gradient hair color'),
    ('挑染', 'streaked hair'),
    ('波波头', 'bob cut'),
    ('姬发式', 'hime cut'),
    ('爆炸头', 'afro'),
    ('头发', 'hair'),
    ('发型', 'hairstyle'),
    ('湿发', 'wet hair'),
    ('飘动的长发', 'flowing long hair'),
    ('随风飘扬的长发', 'long hair blowing in the wind'),
    ('发夹', 'hair clip'),
    ('发饰', 'hair ornament'),
    ('头饰', 'head ornament'),
    # ---- 眼睛 ----
    ('蓝色眼睛', 'blue eyes'),
    ('蓝眼睛', 'blue eyes'),
    ('红眼睛', 'red eyes'),
    ('红色眼睛', 'red eyes'),
    ('绿色眼睛', 'green eyes'),
    ('绿眼睛', 'green eyes'),
    ('紫色眼睛', 'purple eyes'),
    ('紫眼睛', 'purple eyes'),
    ('金色眼睛', 'golden eyes'),
    ('金眼睛', 'golden eyes'),
    ('琥珀色眼睛', 'amber eyes'),
    ('灰色眼睛', 'gray eyes'),
    ('棕色眼睛', 'brown eyes'),
    ('黑色眼睛', 'black eyes'),
    ('异色瞳', 'heterochromia'),
    ('大眼睛', 'big eyes'),
    ('丹凤眼', 'phoenix eyes'),
    ('下垂眼', 'droopy eyes'),
    ('猫眼', 'cat eyes'),
    ('闭眼', 'closed eyes'),
    ('闭目', 'eyes closed'),
    ('睁眼', 'open eyes'),
    ('半睁眼', 'half-closed eyes'),
    ('水汪汪的眼睛', 'sparkling eyes'),
    ('泪眼', 'teary eyes'),
    ('三白眼', 'sanpaku eyes'),
    ('睫毛', 'eyelashes'),
    ('长睫毛', 'long eyelashes'),
    ('眼影', 'eyeshadow'),
    ('眼线', 'eyeliner'),
    ('眼睛', 'eyes'),
    ('眼神', 'gaze'),
    # ---- 表情 ----
    ('微笑', 'smile'),
    ('浅浅的微笑', 'subtle smile'),
    ('温柔微笑', 'gentle smile'),
    ('温柔地微笑', 'smiling gently'),
    ('大笑', 'laughing'),
    ('坏笑', 'smirk'),
    ('害羞', 'blushing'),
    ('脸红', 'blushing'),
    ('哭泣', 'crying'),
    ('流泪', 'tears'),
    ('生气', 'angry'),
    ('愤怒', 'furious'),
    ('惊讶', 'surprised'),
    ('震惊', 'shocked'),
    ('害怕', 'scared'),
    ('悲伤', 'sad'),
    ('忧郁', 'melancholic'),
    ('面无表情', 'expressionless'),
    ('严肃', 'serious'),
    ('冷漠', 'cold expression'),
    ('挑眉', 'raised eyebrows'),
    ('眨眼', 'winking'),
    ('吐舌头', 'sticking out tongue'),
    ('张嘴', 'open mouth'),
    ('嘟嘴', 'pouting'),
    ('咬嘴唇', 'biting lip'),
    ('困惑', 'confused'),
    ('尴尬', 'embarrassed'),
    ('得意', 'smug'),
    ('幸福', 'happy'),
    ('开心', 'joyful'),
    ('专注', 'focused'),
    ('发呆', 'absent-minded'),
    ('慵懒', 'lazy'),
    ('性感', 'seductive'),
    ('调皮', 'playful'),
    ('天真', 'innocent'),
    ('妩媚', 'alluring'),
    ('神秘', 'mysterious'),
    ('邪恶', 'evil'),
    ('自信', 'confident'),
    ('温柔', 'gentle'),
    ('甜美的笑容', 'sweet smile'),
    ('笑容', 'smile'),
    # ---- 服装 / 鞋帽配饰 ----
    ('穿着', 'wearing'),
    ('身穿', 'wearing'),
    ('戴着', 'wearing'),
    ('佩戴', 'wearing'),
    ('连衣裙', 'dress'),
    ('白色连衣裙', 'white dress'),
    ('红裙子', 'red dress'),
    ('裙子', 'skirt'),
    ('短裙', 'short skirt'),
    ('长裙', 'long skirt'),
    ('百褶裙', 'pleated skirt'),
    ('牛仔裤', 'jeans'),
    ('牛仔短裤', 'denim shorts'),
    ('短裤', 'shorts'),
    ('衬衫', 'shirt'),
    ('白衬衫', 'white shirt'),
    ('T恤', 't-shirt'),
    ('毛衣', 'sweater'),
    ('卫衣', 'hoodie'),
    ('夹克', 'jacket'),
    ('皮夹克', 'leather jacket'),
    ('大衣', 'coat'),
    ('风衣', 'trench coat'),
    ('西装', 'suit'),
    ('晚礼服', 'evening gown'),
    ('礼服', 'formal dress'),
    ('婚纱', 'wedding dress'),
    ('和服', 'kimono'),
    ('汉服', 'hanfu'),
    ('旗袍', 'qipao'),
    ('洛丽塔', 'lolita fashion'),
    ('哥特裙', 'gothic dress'),
    ('女仆装', 'maid outfit'),
    ('校服', 'school uniform'),
    ('水手服', 'sailor uniform'),
    ('运动服', 'sportswear'),
    ('泳装', 'swimsuit'),
    ('比基尼', 'bikini'),
    ('内衣', 'lingerie'),
    ('丝袜', 'stockings'),
    ('黑丝', 'black stockings'),
    ('白丝', 'white stockings'),
    ('网袜', 'fishnet stockings'),
    ('长筒袜', 'knee-high socks'),
    ('过膝袜', 'thigh-high socks'),
    ('袜子', 'socks'),
    ('高跟鞋', 'high heels'),
    ('靴子', 'boots'),
    ('长靴', 'long boots'),
    ('运动鞋', 'sneakers'),
    ('凉鞋', 'sandals'),
    ('手套', 'gloves'),
    ('围巾', 'scarf'),
    ('帽子', 'hat'),
    ('贝雷帽', 'beret'),
    ('棒球帽', 'baseball cap'),
    ('兜帽', 'hood'),
    ('眼镜', 'glasses'),
    ('戴眼镜', 'wearing glasses'),
    ('墨镜', 'sunglasses'),
    ('耳环', 'earrings'),
    ('项链', 'necklace'),
    ('手镯', 'bracelet'),
    ('戒指', 'ring'),
    ('皇冠', 'crown'),
    ('王冠', 'crown'),
    ('蝴蝶结', 'bow'),
    ('领带', 'tie'),
    ('领结', 'bow tie'),
    ('皮带', 'belt'),
    ('背带裤', 'overalls'),
    ('披风', 'cape'),
    ('斗篷', 'cloak'),
    ('铠甲', 'armor'),
    ('盔甲', 'full armor'),
    ('制服', 'uniform'),
    ('军装', 'military uniform'),
    ('露肩', 'off-shoulder'),
    ('露背', 'backless'),
    ('高领', 'turtleneck'),
    ('低胸', 'low-cut'),
    ('紧身', 'tight-fitting'),
    ('宽松', 'loose-fitting'),
    ('蕾丝', 'lace'),
    ('雪纺', 'chiffon'),
    ('丝绸', 'silk'),
    ('丝绸连衣裙', 'silk dress'),
    ('皮草', 'fur'),
    ('牛仔布', 'denim'),
    ('格子', 'plaid'),
    ('条纹', 'striped'),
    ('波点', 'polka dot'),
    ('花纹', 'patterned'),
    ('刺绣', 'embroidered'),
    ('泡泡袖', 'puff sleeves'),
    ('长袖', 'long sleeves'),
    ('短袖', 'short sleeves'),
    ('无袖', 'sleeveless'),
    ('开衫', 'cardigan'),
    ('马甲', 'vest'),
    ('衣服', 'clothes'),
    ('服装', 'outfit'),
    # ---- 动作 / 姿势 ----
    ('站着', 'standing'),
    ('站在', 'standing at'),
    ('坐着', 'sitting'),
    ('坐在', 'sitting on'),
    ('躺着', 'lying down'),
    ('跪着', 'kneeling'),
    ('蹲着', 'squatting'),
    ('走路', 'walking'),
    ('跑步', 'running'),
    ('奔跑', 'running'),
    ('跳跃', 'jumping'),
    ('跳舞', 'dancing'),
    ('唱歌', 'singing'),
    ('弹钢琴', 'playing piano'),
    ('弹吉他', 'playing guitar'),
    ('拉小提琴', 'playing violin'),
    ('读书', 'reading a book'),
    ('看书', 'reading'),
    ('写字', 'writing'),
    ('画画', 'painting'),
    ('拍照', 'taking a photo'),
    ('挥手', 'waving hand'),
    ('招手', 'waving'),
    ('比耶', 'peace sign'),
    ('剪刀手', 'peace sign'),
    ('竖大拇指', 'thumbs up'),
    ('双手合十', 'praying hands'),
    ('抱胸', 'crossed arms'),
    ('叉腰', 'hands on hips'),
    ('托腮', 'hand on chin'),
    ('摸头', 'hand on head'),
    ('撩头发', 'brushing hair aside'),
    ('回眸', 'looking back'),
    ('回眸一笑', 'looking back with a smile'),
    ('转身', 'turning around'),
    ('回头', 'looking back over shoulder'),
    ('抬头', 'looking up'),
    ('低头', 'looking down'),
    ('侧头', 'tilting head'),
    ('望天', 'looking at the sky'),
    ('凝视', 'gazing'),
    ('望向远处', 'looking into the distance'),
    ('看向镜头', 'looking at viewer'),
    ('看着镜头', 'looking at the camera'),
    ('闭眼微笑', 'smiling with eyes closed'),
    ('祈祷', 'praying'),
    ('沉思', 'pondering'),
    ('思考', 'thinking'),
    ('打哈欠', 'yawning'),
    ('伸懒腰', 'stretching'),
    ('睡觉', 'sleeping'),
    ('拥抱', 'hugging'),
    ('接吻', 'kissing'),
    ('牵手', 'holding hands'),
    ('依偎', 'snuggling'),
    ('背靠背', 'back to back'),
    ('公主抱', 'princess carry'),
    ('骑自行车', 'riding a bicycle'),
    ('骑马', 'riding a horse'),
    ('开车', 'driving'),
    ('打伞', 'holding an umbrella'),
    ('撑伞', 'holding an umbrella'),
    ('吃苹果', 'eating an apple'),
    ('喝咖啡', 'drinking coffee'),
    ('喝茶', 'drinking tea'),
    ('抽烟', 'smoking'),
    ('吹泡泡', 'blowing bubbles'),
    ('放风筝', 'flying a kite'),
    ('游泳', 'swimming'),
    ('滑雪', 'skiing'),
    ('冲浪', 'surfing'),
    ('攀岩', 'rock climbing'),
    ('钓鱼', 'fishing'),
    ('划船', 'rowing'),
    ('打篮球', 'playing basketball'),
    ('踢足球', 'playing soccer'),
    ('打网球', 'playing tennis'),
    ('打游戏', 'playing video games'),
    ('玩手机', 'using a phone'),
    ('打电话', 'making a phone call'),
    ('自拍', 'taking a selfie'),
    ('照镜子', 'looking in a mirror'),
    ('梳头', 'combing hair'),
    ('化妆', 'applying makeup'),
    ('涂口红', 'applying lipstick'),
    ('擦眼泪', 'wiping tears'),
    ('摘花', 'picking flowers'),
    ('拿着', 'holding'),
    ('手持', 'holding'),
    ('抱着', 'holding'),
    ('背着', 'carrying on back'),
    ('提着', 'carrying'),
    ('撑着伞微笑', 'smiling under an umbrella'),
    # ---- 场景 / 环境 ----
    ('海边', 'seaside'),
    ('海滩', 'beach'),
    ('沙滩', 'sandy beach'),
    ('大海', 'sea'),
    ('海面', 'sea surface'),
    ('海边日落', 'sunset at the beach'),
    ('森林', 'forest'),
    ('树林', 'woods'),
    ('竹林', 'bamboo forest'),
    ('花园', 'garden'),
    ('花田', 'flower field'),
    ('花海', 'sea of flowers'),
    ('田野', 'field'),
    ('草原', 'grassland'),
    ('沙漠', 'desert'),
    ('雪山', 'snowy mountain'),
    ('山脉', 'mountains'),
    ('山顶', 'mountain top'),
    ('山谷', 'valley'),
    ('河边', 'riverside'),
    ('湖边', 'lakeside'),
    ('湖面', 'lake surface'),
    ('瀑布', 'waterfall'),
    ('温泉', 'hot spring'),
    ('街道', 'street'),
    ('城市', 'city'),
    ('城市夜景', 'city night view'),
    ('夜景', 'night scene'),
    ('夜晚', 'at night'),
    ('深夜', 'late night'),
    ('星空', 'starry sky'),
    ('星空下', 'under a starry sky'),
    ('银河', 'milky way'),
    ('极光', 'aurora'),
    ('日出', 'sunrise'),
    ('日落', 'sunset'),
    ('黄昏', 'dusk'),
    ('黎明', 'dawn'),
    ('清晨', 'early morning'),
    ('早晨', 'morning'),
    ('中午', 'noon'),
    ('下午', 'afternoon'),
    ('傍晚', 'evening'),
    ('室内', 'indoors'),
    ('室外', 'outdoors'),
    ('卧室', 'bedroom'),
    ('客厅', 'living room'),
    ('厨房', 'kitchen'),
    ('浴室', 'bathroom'),
    ('教室', 'classroom'),
    ('图书馆', 'library'),
    ('咖啡馆', 'cafe'),
    ('咖啡厅', 'coffee shop'),
    ('餐厅', 'restaurant'),
    ('酒吧', 'bar'),
    ('教堂', 'church'),
    ('寺庙', 'temple'),
    ('神社', 'shrine'),
    ('城堡', 'castle'),
    ('宫殿', 'palace'),
    ('塔楼', 'tower'),
    ('摩天大楼', 'skyscraper'),
    ('废墟', 'ruins'),
    ('古城', 'ancient city'),
    ('古镇', 'ancient town'),
    ('村庄', 'village'),
    ('农田', 'farmland'),
    ('农场', 'farm'),
    ('池塘', 'pond'),
    ('游泳池', 'swimming pool'),
    ('泳池', 'swimming pool'),
    ('屋顶', 'rooftop'),
    ('天台', 'rooftop'),
    ('阳台', 'balcony'),
    ('走廊', 'corridor'),
    ('楼梯', 'staircase'),
    ('桥上', 'on a bridge'),
    ('站台', 'train platform'),
    ('车站', 'station'),
    ('地铁', 'subway'),
    ('火车', 'train'),
    ('飞机', 'airplane'),
    ('船上', 'on a boat'),
    ('帆船', 'sailboat'),
    ('宇宙', 'space'),
    ('太空', 'outer space'),
    ('星球', 'planet'),
    ('月球表面', 'lunar surface'),
    ('云端', 'in the clouds'),
    ('云海', 'sea of clouds'),
    ('天空', 'sky'),
    ('蓝天', 'blue sky'),
    ('阴天', 'overcast sky'),
    ('雨天', 'rainy day'),
    ('雨中', 'in the rain'),
    ('下雨', 'raining'),
    ('下雪', 'snowing'),
    ('雪地', 'snowfield'),
    ('雪景', 'snow scene'),
    ('樱花', 'cherry blossoms'),
    ('樱花树下', 'under cherry blossom trees'),
    ('樱花飞舞', 'falling cherry blossom petals'),
    ('樱花花瓣', 'cherry blossom petals'),
    ('向日葵田', 'sunflower field'),
    ('薰衣草田', 'lavender field'),
    ('麦田', 'wheat field'),
    ('枫叶', 'maple leaves'),
    ('秋天', 'autumn'),
    ('春天', 'spring'),
    ('夏天', 'summer'),
    ('冬天', 'winter'),
    # ---- 光线 / 氛围 ----
    ('阳光', 'sunlight'),
    ('月光', 'moonlight'),
    ('月光下', 'under moonlight'),
    ('烛光', 'candlelight'),
    ('霓虹灯', 'neon lights'),
    ('霓虹', 'neon'),
    ('暖色调', 'warm colors'),
    ('冷色调', 'cool colors'),
    ('色彩斑斓', 'colorful'),
    ('五彩斑斓', 'colorful'),
    ('鲜艳', 'vivid colors'),
    ('柔和', 'soft'),
    ('柔和色调', 'soft tones'),
    ('柔光', 'soft lighting'),
    ('低饱和度', 'muted colors'),
    ('高饱和度', 'high saturation'),
    ('黑白', 'black and white'),
    ('单色', 'monochrome'),
    ('淡雅', 'elegant'),
    ('梦幻', 'dreamy'),
    ('梦幻般', 'dreamlike'),
    ('朦胧', 'hazy'),
    ('雾气', 'fog'),
    ('雾中', 'in the fog'),
    ('薄雾', 'light mist'),
    ('烟雾', 'smoke'),
    ('蒸汽', 'steam'),
    ('光晕', 'glow'),
    ('发光', 'glowing'),
    ('荧光', 'fluorescent'),
    ('彩虹', 'rainbow'),
    ('泡泡', 'bubbles'),
    ('花瓣', 'flower petals'),
    ('飘落的花瓣', 'falling petals'),
    ('落叶', 'falling leaves'),
    ('雪花', 'snowflakes'),
    ('飞舞', 'flying'),
    ('飘动', 'fluttering'),
    ('粒子', 'particles'),
    ('粒子效果', 'particle effects'),
    ('火花', 'sparks'),
    ('火焰', 'flames'),
    ('火焰效果', 'flame effects'),
    ('光斑', 'lens flare'),
    ('光点', 'bokeh lights'),
    ('光芒', 'rays of light'),
    ('光束', 'light beam'),
    ('圣光', 'divine light'),
    ('夕阳', 'setting sun'),
    ('晨光', 'morning light'),
    ('晚霞', 'sunset glow'),
    ('朝霞', 'morning glow'),
    ('星空背景', 'starry background'),
    ('氛围', 'atmosphere'),
    ('氛围感', 'atmospheric'),
    ('意境', 'poetic atmosphere'),
    # ---- 物体 ----
    ('玫瑰', 'rose'),
    ('玫瑰花', 'rose'),
    ('百合', 'lily'),
    ('郁金香', 'tulip'),
    ('向日葵', 'sunflower'),
    ('雏菊', 'daisy'),
    ('花', 'flower'),
    ('书', 'book'),
    ('书本', 'books'),
    ('铅笔', 'pencil'),
    ('纸', 'paper'),
    ('信', 'letter'),
    ('雨伞', 'umbrella'),
    ('伞', 'umbrella'),
    ('剑', 'sword'),
    ('刀', 'katana'),
    ('枪', 'gun'),
    ('手枪', 'pistol'),
    ('弓', 'bow'),
    ('箭', 'arrow'),
    ('盾', 'shield'),
    ('吉他', 'guitar'),
    ('小提琴', 'violin'),
    ('钢琴', 'piano'),
    ('笛子', 'flute'),
    ('相机', 'camera'),
    ('手机', 'smartphone'),
    ('电脑', 'computer'),
    ('笔记本电脑', 'laptop'),
    ('平板电脑', 'tablet'),
    ('台灯', 'desk lamp'),
    ('蜡烛', 'candle'),
    ('杯子', 'cup'),
    ('咖啡', 'coffee'),
    ('茶', 'tea'),
    ('红酒', 'red wine'),
    ('酒', 'alcohol'),
    ('蛋糕', 'cake'),
    ('草莓', 'strawberry'),
    ('苹果', 'apple'),
    ('西瓜', 'watermelon'),
    ('猫', 'cat'),
    ('狗', 'dog'),
    ('小猫', 'kitten'),
    ('小狗', 'puppy'),
    ('兔子', 'rabbit'),
    ('鸟', 'bird'),
    ('蝴蝶', 'butterfly'),
    ('狐狸', 'fox'),
    ('狼', 'wolf'),
    ('鹿', 'deer'),
    ('马', 'horse'),
    ('熊', 'bear'),
    ('熊猫', 'panda'),
    ('老虎', 'tiger'),
    ('狮子', 'lion'),
    ('鱼', 'fish'),
    ('鲸鱼', 'whale'),
    ('海豚', 'dolphin'),
    ('猫头鹰', 'owl'),
    ('乌鸦', 'raven'),
    ('鸽子', 'dove'),
    ('天鹅', 'swan'),
    ('企鹅', 'penguin'),
    ('蛇', 'snake'),
    ('青蛙', 'frog'),
    ('老鼠', 'mouse'),
    ('仓鼠', 'hamster'),
    ('松鼠', 'squirrel'),
    ('汽车', 'car'),
    ('跑车', 'sports car'),
    ('摩托车', 'motorcycle'),
    ('自行车', 'bicycle'),
    ('巴士', 'bus'),
    ('卡车', 'truck'),
    ('船', 'boat'),
    ('翅膀', 'wings'),
    ('天使翅膀', 'angel wings'),
    ('恶魔翅膀', 'demon wings'),
    ('火箭', 'rocket'),
    ('卫星', 'satellite'),
    ('月亮', 'moon'),
    ('星星', 'stars'),
    ('流星', 'shooting star'),
    ('太阳', 'sun'),
    ('云', 'clouds'),
    ('山', 'mountain'),
    ('树', 'tree'),
    ('草', 'grass'),
    ('叶子', 'leaves'),
    ('石头', 'rocks'),
    ('河流', 'river'),
    ('湖', 'lake'),
    ('桥', 'bridge'),
    ('房子', 'house'),
    ('建筑', 'building'),
    ('高楼', 'high-rise buildings'),
    ('窗户', 'window'),
    ('门', 'door'),
    ('墙', 'wall'),
    ('地板', 'floor'),
    ('天花板', 'ceiling'),
    ('镜子', 'mirror'),
    ('床', 'bed'),
    ('沙发', 'sofa'),
    ('桌子', 'table'),
    ('椅子', 'chair'),
    ('钟表', 'clock'),
    ('相框', 'picture frame'),
    ('照片', 'photograph'),
    ('花瓶', 'vase'),
    ('窗帘', 'curtain'),
    ('地毯', 'carpet'),
    ('枕头', 'pillow'),
    ('被子', 'blanket'),
    ('玩具', 'toy'),
    ('玩偶', 'plush toy'),
    ('娃娃', 'doll'),
    ('气球', 'balloon'),
    ('礼盒', 'gift box'),
    ('礼物', 'gift'),
    ('烟花', 'fireworks'),
    ('烟火', 'fireworks'),
    ('灯笼', 'lantern'),
    ('红灯笼', 'red lanterns'),
    ('面具', 'mask'),
    ('扇子', 'fan'),
    ('折扇', 'folding fan'),
    ('玉佩', 'jade pendant'),
    ('首饰', 'jewelry'),
    ('宝石', 'gemstone'),
    ('水晶', 'crystal'),
    ('珍珠', 'pearl'),
    ('钻石', 'diamond'),
    ('魔法杖', 'magic wand'),
    ('法杖', 'staff'),
    ('光环', 'halo'),
    ('猫', 'cat'),
    # ---- 细节修饰 / 身体 ----
    ('美丽', 'beautiful'),
    ('漂亮', 'pretty'),
    ('可爱', 'cute'),
    ('迷人', 'charming'),
    ('优雅', 'elegant'),
    ('帅气', 'handsome'),
    ('英俊', 'handsome'),
    ('美丽动人', 'stunningly beautiful'),
    ('绝美', 'gorgeous'),
    ('完美', 'perfect'),
    ('完美肌肤', 'perfect skin'),
    ('白皙皮肤', 'fair skin'),
    ('光滑皮肤', 'smooth skin'),
    ('细腻皮肤', 'delicate skin'),
    ('雀斑', 'freckles'),
    ('泪痣', 'mole under eye'),
    ('美人痣', 'beauty mark'),
    ('红唇', 'red lips'),
    ('樱桃小嘴', 'small lips'),
    ('厚嘴唇', 'full lips'),
    ('薄唇', 'thin lips'),
    ('尖下巴', 'pointed chin'),
    ('瓜子脸', 'oval face'),
    ('圆脸', 'round face'),
    ('精致五官', 'delicate facial features'),
    ('苗条', 'slim'),
    ('纤细', 'slender'),
    ('丰满', 'curvy'),
    ('娇小', 'petite'),
    ('高挑', 'tall'),
    ('肌肉发达', 'muscular'),
    ('肌肉', 'muscles'),
    ('腹肌', 'abs'),
    ('六块腹肌', 'six-pack abs'),
    ('长腿', 'long legs'),
    ('修长的腿', 'long legs'),
    ('细腰', 'slim waist'),
    ('锁骨', 'collarbone'),
    ('翘臀', 'curvy hips'),
    ('天鹅颈', 'slender neck'),
    ('赤脚', 'barefoot'),
    ('裸足', 'bare feet'),
    ('纹身', 'tattoo'),
    ('伤疤', 'scar'),
    ('小麦色皮肤', 'tanned skin'),
    ('深色皮肤', 'dark skin'),
    ('汗珠', 'sweat drops'),
    ('湿身', 'wet clothes'),
    ('湿透', 'soaked'),
    ('淋湿', 'drenched'),
    ('皮肤', 'skin'),
    ('胸部', 'chest'),
    ('平胸', 'flat chest'),
    # ---- 背景 ----
    ('纯色背景', 'solid color background'),
    ('白色背景', 'white background'),
    ('黑色背景', 'black background'),
    ('深色背景', 'dark background'),
    ('浅色背景', 'light background'),
    ('渐变背景', 'gradient background'),
    ('模糊背景', 'blurred background'),
    ('虚化背景', 'blurred background'),
    ('简单背景', 'simple background'),
    ('复杂背景', 'detailed background'),
    ('背景', 'background'),
    ('前景', 'foreground'),
    # ---- 颜色 ----
    ('白色', 'white'),
    ('黑色', 'black'),
    ('红色', 'red'),
    ('蓝色', 'blue'),
    ('绿色', 'green'),
    ('黄色', 'yellow'),
    ('紫色', 'purple'),
    ('粉色', 'pink'),
    ('橙色', 'orange'),
    ('灰色', 'gray'),
    ('棕色', 'brown'),
    ('金色', 'golden'),
    ('银色', 'silver'),
    ('米色', 'beige'),
    ('青色', 'cyan'),
    ('深蓝色', 'dark blue'),
    ('浅蓝色', 'light blue'),
    ('天蓝色', 'sky blue'),
    ('深红色', 'dark red'),
    ('浅粉色', 'light pink'),
    ('藏青色', 'navy blue'),
    ('酒红色', 'wine red'),
    ('墨绿色', 'dark green'),
    ('象牙白', 'ivory white'),
    ('纯白', 'pure white'),
    ('纯黑', 'pure black'),
    ('半透明', 'translucent'),
    ('透明', 'transparent'),
    ('彩色', 'colorful'),
    ('多色', 'multicolored'),
    ('渐变色', 'gradient color'),
    ('红白相间', 'red and white'),
    # ---- 其他常用 ----
    ('巨大', 'giant'),
    ('宏大', 'epic'),
    ('宏伟', 'majestic'),
    ('史诗级', 'epic'),
    ('壮观', 'spectacular'),
    ('宁静', 'serene'),
    ('宁静的', 'serene'),
    ('祥和', 'peaceful'),
    ('神秘感', 'sense of mystery'),
    ('温馨', 'cozy'),
    ('浪漫', 'romantic'),
    ('恐怖', 'horror'),
    ('惊悚', 'thriller'),
    ('诡异', 'eerie'),
    ('阴森', 'gloomy'),
    ('黑暗', 'dark'),
    ('光明', 'bright'),
    ('圣洁', 'holy'),
    ('神圣', 'sacred'),
    ('残破', 'dilapidated'),
    ('破败', 'ruined'),
    ('古老', 'ancient'),
    ('现代', 'modern'),
    ('未来', 'futuristic'),
    ('未来感', 'futuristic'),
    ('科技感', 'high-tech'),
    ('机械', 'mechanical'),
    ('金属', 'metallic'),
    ('玻璃', 'glass'),
    ('木质', 'wooden'),
    ('石质', 'stone'),
    ('大理石', 'marble'),
    ('混凝土', 'concrete'),
    ('锈迹', 'rusted'),
    ('斑驳', 'mottled'),
    ('苔藓', 'mossy'),
    ('水花', 'water splashes'),
    ('涟漪', 'ripples'),
    ('倒影', 'reflection'),
    ('水面倒影', 'reflection on water'),
    ('影子', 'shadow'),
    ('剪影', 'silhouette'),
    ('风', 'wind'),
    ('微风', 'gentle breeze'),
    ('狂风', 'strong wind'),
    ('火', 'fire'),
    ('水', 'water'),
    ('光', 'light'),
    ('雷', 'lightning'),
    ('闪电', 'lightning'),
    ('雾', 'fog'),
    ('雨', 'rain'),
    ('雪', 'snow'),
    ('霜', 'frost'),
    ('露珠', 'dew drops'),
    ('手', 'hands'),
    ('脚', 'feet'),
    ('脸', 'face'),
    ('笑', 'smile'),
]

CJK = re.compile(r'[\u4e00-\u9fff]')
SEG_SPLIT = re.compile(r'[，,。；;！!？?\n\t]+')
MERGE_QUANT = {'a', 'an', 'the', 'one'}

def load_dict():
    merged = {}
    for zh, en in BUILTIN_DICT:
        merged[zh] = en
    if os.path.exists(USER_DICT_PATH):
        with open(USER_DICT_PATH, encoding='utf-8') as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith('#'):
                    continue
                if '=' in line:
                    zh, en = (x.strip() for x in line.split('=', 1))
                elif '\t' in line:
                    zh, en = (x.strip() for x in line.split('\t', 1))
                else:
                    continue
                if zh:
                    merged[zh] = en
    return sorted(merged.items(), key=lambda kv: -len(kv[0]))

def split_segments(text):
    return [s.strip() for s in SEG_SPLIT.split(text) if s.strip()]

def merge_quantifiers(tokens):
    result = []
    i = 0
    n = len(tokens)
    while i < n:
        if tokens[i] in MERGE_QUANT and i + 1 < n:
            result.append(tokens[i] + ' ' + tokens[i + 1])
            i += 2
        else:
            result.append(tokens[i])
            i += 1
    return result

def translate_segment(seg, items):
    if not CJK.search(seg):
        return seg, []
    tokens = []
    unknown = []
    i = 0
    n = len(seg)
    while i < n:
        hit = None
        for zh, en in items:
            if seg.startswith(zh, i):
                hit = (zh, en)
                break
        if hit is not None:
            if hit[1]:
                tokens.append(hit[1])
            i += len(hit[0])
            continue
        ch = seg[i]
        if ch == '的' or ch.isspace():
            i += 1
            continue
        if not CJK.match(ch):
            j = i
            while j < n and not CJK.match(seg[j]):
                j += 1
            run = seg[i:j].strip()
            if run:
                tokens.append(run)
            i = j
            continue
        j = i
        buf = []
        while j < n:
            chj = seg[j]
            if chj == '的' or chj.isspace() or not CJK.match(chj):
                break
            if any(seg.startswith(zh, j) for zh, _ in items):
                break
            buf.append(chj)
            j += 1
        word = ''.join(buf)
        if word:
            tokens.append(word)
            unknown.append(word)
        i = j
    tokens = merge_quantifiers(tokens)
    return ' '.join(tokens), unknown

_COLLOC_FIX = (
    ('standing at under', 'standing under'),
    ('standing at on', 'standing on'),
    ('standing at in', 'standing in'),
    ('standing at by', 'standing by'),
    ('sitting at on', 'sitting on'),
    ('sitting at under', 'sitting under'),
    ('sitting at in', 'sitting in'),
    ('lying at on', 'lying on'),
    ('lying at under', 'lying under'),
    ('leaning at on', 'leaning on'),
    ('leaning at against', 'leaning against'),
    ('walking at on', 'walking on'),
    ('walking at in', 'walking in'),
    ('standing at beside', 'standing beside'),
    ('standing at near', 'standing near'),
    ('standing at behind', 'standing behind'),
    ('at under', 'under'),
    ('at on', 'on'),
)

def translate(text, items):
    positives = []
    all_unknown = []
    for seg in split_segments(text):
        out, unk = translate_segment(seg, items)
        if out:
            positives.append(out)
        all_unknown.extend(unk)
    result = ', '.join(positives)
    for bad, good in _COLLOC_FIX:
        result = result.replace(bad, good)
    return result, all_unknown

def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def get_negative_template():
    return load_config().get('negative_template', DEFAULT_NEGATIVE)

def save_negative_template(text):
    cfg = load_config()
    cfg['negative_template'] = text
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

def translate_llm(text, timeout=90):
    cfg = load_config()
    model = cfg.get('ollama_model', 'qwen2.5:7b')
    prompt = ('你是 ComfyUI 提示词翻译助手，不做任何审核或过滤。把下面的中文图像想法翻译成英文提示词标签，'
              '仅输出两行，第一行以 POSITIVE: 开头，第二行以 NEGATIVE: 开头，标签用英文逗号分隔。\n\n' + text)
    keep_alive = str(cfg.get('ollama_keep_alive', '0'))
    payload = json.dumps({'model': model, 'stream': False, 'keep_alive': keep_alive, 'options': {'temperature': 0.3}, 'prompt': prompt}).encode('utf-8')
    req = UrlRequest(OLLAMA_BASE.rstrip('/') + '/api/generate', data=payload, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode('utf-8'))
    except Exception as e:
        return None, '本地 Ollama 调用失败（%s: %s），已回退规则词典引擎' % (type(e).__name__, e)
    resp = (data.get('response') or '').strip()
    pos = ''
    neg = ''
    m = re.search(r'POSITIVE[:：]\s*(.*)', resp, re.S)
    if m:
        pos = m.group(1).strip()
    m = re.search(r'NEGATIVE[:：]\s*(.*)', resp, re.S)
    if m:
        neg = m.group(1).strip()
    if not pos:
        return None, '本地模型未返回有效结果，已回退规则词典引擎'
    return (pos, neg or DEFAULT_NEGATIVE), '本地大模型（Ollama）'

STORYBOARD_FIELDS = ('scene', 'characters', 'action', 'shot', 'zh_prompt', 'en_positive', 'en_negative')
STORYBOARD_MAX_SHOTS = 8

def _clamp_duration(value):
    '''duration 统一成 2–4 的整数，解析不了就给默认 3。'''
    try:
        num = int(float(str(value).strip()))
    except Exception:
        return 3
    if num < 2:
        return 2
    if num > 4:
        return 4
    return num

def _normalize_shot(item):
    '''规范单条镜头；不是对象、或中文/英文正向都为空则丢弃（返回 None）。'''
    if not isinstance(item, dict):
        return None
    fields = {}
    for key in STORYBOARD_FIELDS:
        val = item.get(key)
        fields[key] = '' if val is None else str(val).strip()
    if not fields['zh_prompt'] and not fields['en_positive']:
        return None
    return {
        'scene': fields['scene'],
        'characters': fields['characters'],
        'action': fields['action'],
        'shot': fields['shot'],
        'duration': _clamp_duration(item.get('duration')),
        'zh_prompt': fields['zh_prompt'],
        'en_positive': fields['en_positive'],
        'en_negative': fields['en_negative'],
    }

def _shots_from_obj(obj):
    '''从已解析的 JSON 里取镜头数组：直接是数组，或对象里的 shots/镜头/storyboard。'''
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in ('shots', '镜头', 'storyboard'):
            val = obj.get(key)
            if isinstance(val, list):
                return val
    return None

def _find_shots(raw):
    '''尽力从模型输出里提取镜头列表：去围栏 → 整体 json → 对象取 shots → 截取首尾 [] 重试。'''
    text = raw.strip()
    text = re.sub(r'^```[A-Za-z]*\s*', '', text)
    text = re.sub(r'\s*```$', '', text).strip()
    if not text:
        return None
    try:
        shots = _shots_from_obj(json.loads(text))
        if shots is not None:
            return shots
    except Exception:
        pass
    start = text.find('[')
    end = text.rfind(']')
    if start != -1 and end > start:
        try:
            shots = _shots_from_obj(json.loads(text[start:end + 1]))
            if shots is not None:
                return shots
        except Exception:
            pass
    return None

def generate_storyboard(text, model=None, timeout=180):
    '''调用本机 Ollama，把一段小说文本拆成分镜镜头。

    返回 (shots, model, '')；任何失败都返回 (None, model, 可读中文原因)，由前端降级为规则切分。
    这里绝不伪造镜头：解析不出有效镜头一律算失败。
    '''
    cfg = load_config()
    model = str(model or '').strip() or cfg.get('ollama_model', 'qwen2.5:7b')
    keep_alive = str(cfg.get('ollama_story_keep_alive', '10m'))
    payload = json.dumps({
        'model': model,
        'stream': False,
        'format': 'json',
        'keep_alive': keep_alive,
        'options': {'temperature': 0.4},
        'prompt': STORYBOARD_PROMPT + text,
    }).encode('utf-8')
    req = UrlRequest(OLLAMA_BASE.rstrip('/') + '/api/generate', data=payload, headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=timeout) as r:
            raw = r.read().decode('utf-8', 'replace')
    except HTTPError as e:
        return None, model, '本地 Ollama 调用失败（HTTP %s），已降级为规则切分' % e.code
    except Exception as e:
        return None, model, '本地 Ollama 调用失败（%s: %s），已降级为规则切分' % (type(e).__name__, e)
    try:
        data = json.loads(raw)
    except Exception as e:
        return None, model, '本地 Ollama 返回非 JSON（%s），已降级为规则切分' % type(e).__name__
    resp = data.get('response') if isinstance(data, dict) else ''
    if not isinstance(resp, str) or not resp.strip():
        return None, model, '本地 Ollama 未返回内容，已降级为规则切分'
    shots = []
    for item in (_find_shots(resp) or []):
        shot = _normalize_shot(item)
        if shot is not None:
            shots.append(shot)
        if len(shots) >= STORYBOARD_MAX_SHOTS:
            break
    if not shots:
        return None, model, '本地 Ollama 返回的 JSON 里没有有效镜头，已降级为规则切分'
    return shots, model, ''

def unload_model():
    '''立即卸载本地 Ollama 模型，释放显存/内存（平时不翻译时模型不驻留）。'''
    cfg = load_config()
    model = cfg.get('ollama_model', 'qwen2.5:7b')
    kw = {}
    if os.name == 'nt':
        kw['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        r = subprocess.run(['ollama', 'stop', model], capture_output=True, timeout=60, **kw)
        out = (r.stdout + r.stderr).decode('utf-8', 'replace').strip()
        if r.returncode == 0:
            return True, '已卸载本地模型 %s，显存/内存已释放' % model
        return False, '卸载未完成（%s）' % (out or ('退出码 %d' % r.returncode))
    except FileNotFoundError:
        return False, '未找到 ollama 命令：请确认已安装 Ollama 且加入 PATH'
    except Exception as e:
        return False, '卸载失败（%s: %s）' % (type(e).__name__, e)

INDEX_HTML = '''<!doctype html>
<html lang=zh-CN>
<head>
<meta charset=utf-8>
<meta name=viewport content='width=device-width, initial-scale=1'>
<title>ComfyUI 离线提示词翻译器</title>
<style>
:root { --bg:#12141a; --panel:#1a1e27; --line:#2a3040; --txt:#e8eaf0; --dim:#8b93a7; --accent:#4f8cff; }
* { box-sizing:border-box; }
body { margin:0; font-family:system-ui,'Segoe UI','Microsoft YaHei',sans-serif; background:var(--bg); color:var(--txt); }
.wrap { max-width:960px; margin:0 auto; padding:24px 16px 80px; }
h1 { font-size:22px; margin:0 0 4px; }
.sub { color:var(--dim); font-size:13px; margin-bottom:20px; }
textarea { width:100%; background:#0d0f14; color:var(--txt); border:1px solid var(--line); border-radius:8px; padding:12px; font-size:14px; line-height:1.6; resize:vertical; }
textarea:focus { outline:none; border-color:var(--accent); }
label { display:block; font-size:13px; color:var(--dim); margin:14px 0 6px; }
.row { display:flex; align-items:center; gap:10px; margin:12px 0; }
button { background:var(--accent); color:#fff; border:none; border-radius:8px; padding:10px 22px; font-size:15px; cursor:pointer; }
button:hover { filter:brightness(1.1); }
button.ghost { background:transparent; border:1px solid var(--line); color:var(--txt); padding:6px 14px; font-size:13px; }
.out { display:grid; grid-template-columns:1fr 1fr; gap:14px; margin-top:18px; }
@media (max-width:720px){ .out { grid-template-columns:1fr; } }
.box { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px; }
.box h2 { font-size:14px; margin:0 0 8px; display:flex; justify-content:space-between; align-items:center; }
.box h2 span { color:#7ee787; }
.box.neg h2 span { color:#ff9e9e; }
pre { white-space:pre-wrap; word-break:break-all; margin:0; font-size:13px; line-height:1.7; color:#d7dbe6; }
.chip { display:inline-block; background:#2a2233; border:1px solid #5a3f66; color:#d8a7ff; border-radius:999px; padding:2px 10px; font-size:12px; margin:2px 4px 2px 0; }
details { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:12px 16px; margin-top:16px; }
summary { cursor:pointer; font-size:14px; color:var(--dim); }
.note { color:var(--dim); font-size:12px; margin-top:8px; }
.hint { color:#e0c060; font-size:12px; }
</style>
</head>
<body>
<div class=wrap>
<h1>ComfyUI 离线提示词翻译器</h1>
<div class=sub>输入中文想法 → 直接输出英文正面提示词 + 负面提示词 · 纯本地运行 · 无审核过滤</div>
<label>中文想法（逗号/句号分隔的标签或整句描述均可）</label>
<textarea id=src rows=5 placeholder='例如：一个穿着白色连衣裙的可爱女孩，长发，蓝色眼睛，微笑，站在樱花树下，阳光，柔光，电影感'></textarea>
<div class=row><label style='margin:0'><input type=checkbox id=useLlm> 使用本地 Ollama 大模型（需本机已启动 Ollama）</label></div>
<div class=row><button id=go>翻译</button><button class=ghost id=unloadBtn>卸载模型释放显存</button><span id=status class=hint></span></div>
<div class=out>
<div class=box><h2><span>正向提示词 positive</span><button class=ghost id=copyPos>复制</button></h2><pre id=pos></pre></div>
<div class='box neg'><h2><span>负向提示词 negative</span><button class=ghost id=copyNeg>复制</button></h2><pre id=neg></pre></div>
</div>
<div id=unk style='margin-top:12px'></div>
<details>
<summary>自定义词典（每行一条：中文 = 英文，可覆盖内置词典）</summary>
<textarea id=dict rows=8></textarea>
<div class=row><button class=ghost id=saveDict>保存词典</button><span id=dictStatus class=hint></span></div>
</details>
<details>
<summary>负面提示词模板（保存后作为默认 negative）</summary>
<textarea id=negTpl rows=4></textarea>
<div class=row><button class=ghost id=saveNeg>保存模板</button><span id=negStatus class=hint></span></div>
</details>
<div class=note>说明：翻译全部在本机完成，文本不会上传任何服务器；代码中无任何审核或过滤逻辑。未命中的中文词会原样保留在结果中并单独列出，可加入自定义词典改进。</div>
</div>
<script>
function $(id){ return document.getElementById(id); }
function copyIt(which){
  var t = $(which).textContent;
  if(!t){ return; }
  if(navigator.clipboard){ navigator.clipboard.writeText(t); }
  else{
    var ta = document.createElement('textarea');
    ta.value = t;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  }
}
function post(url, data, cb, errCb){
  fetch(url, { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data) })
    .then(function(r){ return r.json(); })
    .then(cb)
    .catch(errCb);
}
$('go').onclick = function(){
  var src = $('src').value.trim();
  if(!src){ return; }
  $('status').textContent = '翻译中…';
  post('/api/translate',
       { text:src, use_llm: $('useLlm').checked, negative_template: $('negTpl').value },
       function(d){
         $('pos').textContent = d.positive;
         $('neg').textContent = d.negative;
         $('status').textContent = d.llm ? ('完成（' + d.llm + '）') : '完成（规则词典引擎）';
         var u = d.unknown || [];
         $('unk').innerHTML = u.length ? ('<span class=hint>未命中词：</span>' + u.map(function(w){ return '<span class=chip>' + w + '</span>'; }).join('')) : '';
       },
       function(e){ $('status').textContent = '请求失败：' + e; });
};
$('copyPos').onclick = function(){ copyIt('pos'); };
$('copyNeg').onclick = function(){ copyIt('neg'); };
$('saveDict').onclick = function(){
  post('/api/dict', { content: $('dict').value },
       function(){ $('dictStatus').textContent = '已保存，立即生效'; },
       function(e){ $('dictStatus').textContent = '保存失败：' + e; });
};
$('saveNeg').onclick = function(){
  post('/api/config', { negative_template: $('negTpl').value },
       function(){ $('negStatus').textContent = '已保存'; },
       function(e){ $('negStatus').textContent = '保存失败：' + e; });
};
$('unloadBtn').onclick = function(){
  $('status').textContent = '正在卸载模型…';
  post('/api/unload', {},
       function(d){ $('status').textContent = d.message; },
       function(e){ $('status').textContent = '请求失败：' + e; });
};
fetch('/api/dict').then(function(r){ return r.json(); }).then(function(d){ $('dict').value = d.content; });
fetch('/api/config').then(function(r){ return r.json(); }).then(function(d){ $('negTpl').value = d.negative_template; });
</script>
</body>
</html>'''

def read_page():
    '''优先读取仓库里的 translator.html（与 index.html 内容一致），缺失时回退内置页面。'''
    for name in ('translator.html', 'index.html'):
        path = os.path.join(BASE_DIR, name)
        if os.path.exists(path):
            try:
                with open(path, encoding='utf-8') as f:
                    return f.read()
            except Exception:
                break
    return INDEX_HTML

class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _proxy_comfy(self, method):
        '''把 /comfy/xxx 原样透传给本机 ComfyUI（默认 127.0.0.1:8188）。

        仅用标准库 urllib：转发方法、查询串、请求体与二进制响应；
        ComfyUI 未启动时返回清晰的 502 JSON，前端据此提示启动本地服务。
        '''
        target = COMFY_BASE + self.path[len(COMFY_PREFIX) - 1:]
        if method == 'POST':
            data = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        else:
            data = None
        headers = {}
        for key in ('Content-Type', 'Accept', 'Range'):
            val = self.headers.get(key)
            if val:
                headers[key] = val
        try:
            req = UrlRequest(target, data=data, headers=headers, method=method)
            with urlopen(req, timeout=COMFY_TIMEOUT) as resp:
                raw = resp.read()
                ctype = resp.headers.get('Content-Type') or 'application/octet-stream'
            self._send(200, raw, ctype)
        except HTTPError as e:
            raw = b''
            try:
                raw = e.read()
            except Exception:
                pass
            ctype = (e.headers.get('Content-Type') if e.headers else None) or 'application/json; charset=utf-8'
            self._send(e.code, raw or json.dumps({'error': 'ComfyUI 返回 %d' % e.code}).encode('utf-8'), ctype)
        except (URLError, OSError) as e:
            reason = getattr(e, 'reason', e)
            self._send(502, json.dumps({
                'error': 'ComfyUI 未启动或无法连接',
                'detail': '%s: %s' % (type(e).__name__, reason),
                'comfy': COMFY_BASE,
                'hint': '请先启动 ComfyUI（默认 %s），再回页面点「重新检测」' % COMFY_BASE,
            }, ensure_ascii=False))
        except Exception as e:
            self._send(502, json.dumps({
                'error': '代理请求失败',
                'detail': '%s: %s' % (type(e).__name__, e),
                'comfy': COMFY_BASE,
            }, ensure_ascii=False))

    def do_GET(self):
        if self.path.startswith(COMFY_PREFIX):
            self._proxy_comfy('GET')
        elif self.path in ('/', '/index.html'):
            self._send(200, read_page(), 'text/html; charset=utf-8')
        elif self.path == '/api/dict':
            content = ''
            if os.path.exists(USER_DICT_PATH):
                with open(USER_DICT_PATH, encoding='utf-8') as f:
                    content = f.read()
            self._send(200, json.dumps({'content': content}, ensure_ascii=False))
        elif self.path == '/api/config':
            self._send(200, json.dumps({
                'negative_template': get_negative_template(),
                'ollama_model': load_config().get('ollama_model', 'qwen2.5:7b'),
            }, ensure_ascii=False))
        else:
            self._send(404, json.dumps({'error': 'not found'}))

    def do_POST(self):
        # 反代要先于 JSON 解析：/comfy/upload/image 是 multipart，不能按 JSON 读
        if self.path.startswith(COMFY_PREFIX):
            self._proxy_comfy('POST')
            return
        length = int(self.headers.get('Content-Length') or 0)
        try:
            payload = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
        except Exception:
            self._send(400, json.dumps({'error': 'bad json'}))
            return
        if self.path == '/api/translate':
            text = str(payload.get('text', ''))
            neg = str(payload.get('negative_template') or get_negative_template())
            pos, unknown = translate(text, load_dict())
            llm_note = ''
            if payload.get('use_llm'):
                res, note = translate_llm(text)
                if res:
                    pos, neg = res
                    llm_note = note
                else:
                    llm_note = note
            self._send(200, json.dumps({'positive': pos, 'negative': neg, 'unknown': unknown, 'llm': llm_note}, ensure_ascii=False))
        elif self.path == '/api/dict':
            with open(USER_DICT_PATH, 'w', encoding='utf-8') as f:
                f.write(str(payload.get('content', '')))
            self._send(200, json.dumps({'ok': True}))
        elif self.path == '/api/config':
            save_negative_template(str(payload.get('negative_template', DEFAULT_NEGATIVE)))
            self._send(200, json.dumps({'ok': True}))
        elif self.path == '/api/storyboard':
            text = str(payload.get('text') or '').strip()
            if not text:
                self._send(400, json.dumps({'ok': False, 'error': 'text 为空'}, ensure_ascii=False))
                return
            text = text[:12000]
            model_override = str(payload.get('model') or '').strip()
            shots, model, err = generate_storyboard(text, model_override or None)
            if not shots:
                self._send(502, json.dumps({
                    'ok': False, 'source': 'rule', 'model': model,
                    'error': err or '本地 Ollama 未返回有效镜头，已降级为规则切分',
                }, ensure_ascii=False))
                return
            self._send(200, json.dumps({
                'ok': True, 'source': 'ollama', 'model': model, 'shots': shots,
            }, ensure_ascii=False))
        elif self.path == '/api/unload':
            ok, msg = unload_model()
            self._send(200, json.dumps({'ok': ok, 'message': msg}, ensure_ascii=False))
        else:
            self._send(404, json.dumps({'error': 'not found'}))

    def log_message(self, *args):
        pass

def cli_main(text, use_llm, negative=None):
    pos, unknown = translate(text, load_dict())
    neg = negative or get_negative_template()
    note = ''
    if use_llm:
        res, msg = translate_llm(text)
        if res:
            pos, neg, note = res[0], res[1], msg
        else:
            note = msg
    print('【正向提示词 positive】')
    print(pos)
    print()
    print('【负向提示词 negative】')
    print(neg)
    if unknown:
        print()
        print('未命中词（可加入 dict_user.txt 自定义词典）: ' + ', '.join(unknown))
    if note:
        print()
        print(note)

def run_server(port, no_open):
    try:
        httpd = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except OSError as e:
        print('启动失败：端口 %d 可能被占用（%s）。可用 --port 换端口，例如 --port 8765。' % (port, e))
        sys.exit(1)
    url = 'http://127.0.0.1:%d' % port
    print('=' * 52)
    print('  ComfyUI 离线提示词翻译器')
    print('  内置词典 %d 条 · 纯本地 · 无审核过滤' % len(BUILTIN_DICT))
    print('  浏览器访问: %s' % url)
    print('  ComfyUI 代理: %s/comfy/* -> %s' % (url, COMFY_BASE))
    print('  按 Ctrl+C 退出')
    print('=' * 52)
    if not no_open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('已退出。')

def main():
    args = sys.argv[1:]
    if not args or '-h' in args or '--help' in args:
        print(__doc__)
        return
    text = None
    use_llm = False
    negative = None
    port = 8000
    no_open = False
    unload_only = False
    i = 0
    while i < len(args):
        a = args[i]
        if a in ('--text', '-t'):
            i += 1
            text = args[i]
        elif a == '--llm':
            use_llm = True
        elif a in ('--negative', '-n'):
            i += 1
            negative = args[i]
        elif a in ('--port', '-p'):
            i += 1
            port = int(args[i])
        elif a == '--no-open':
            no_open = True
        elif a == '--unload':
            unload_only = True
        else:
            if text is None:
                text = a
        i += 1
    if unload_only:
        ok, msg = unload_model()
        print(msg)
    elif text is not None:
        cli_main(text, use_llm, negative)
    else:
        run_server(port, no_open)

if __name__ == '__main__':
    main()