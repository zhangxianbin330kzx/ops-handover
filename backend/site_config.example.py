"""部署适配配置。切换生产前先完成 site_adapters.py 中的真实接口适配。"""

# 项目唯一运行模式开关；OPS_MODE 环境变量可覆盖。
RUN_MODE = "production"

# 页头帮助与反馈入口，填写完整 http(s) 链接；留空时显示“暂未开放”。
HELP_URL = ""
FEEDBACK_URL = ""
# 页头“值班日历”跳转页面，填写完整 http(s) 链接；不是排班查询接口 DUTY_URL。
DUTY_CALENDAR_URL = ""
# 页头“值班签到”跳转页面，填写完整 http(s) 链接；留空时显示“暂未开放”。
DUTY_SIGNIN_URL = ""

# 填写完整请求地址和 key 后启用；不会自动追加 /v1 或其他路径。
# 配置留空时不会发送请求，凭据只留在服务端。
AI_ASSISTANT_ENABLED = False
AI_ASSISTANT_URL = ""
AI_ASSISTANT_API_KEY = ""
# 模型名沿用用户提供的调用示例，可按现场实际名称修改。
AI_ASSISTANT_MODEL = "example-model"
AI_ASSISTANT_MAX_TOKENS = 16384
AI_ASSISTANT_ENABLE_THINKING = True
# 按现场网关能力填写；缺省保持原请求方式，不会自动猜测供应方。
AI_ASSISTANT_THINKING_STYLE = "chat_template_kwargs"  # thinking / enable_thinking / omit
AI_ASSISTANT_STREAM = True  # False 请求普通 Chat Completions JSON
AI_ASSISTANT_RESPONSE_FORMAT = "prompt"  # 网关确认支持时改为 json_object

# 填写部署环境的排班查询地址，例如 https://schedule.example.invalid/api/team-schedule。
# 留空时明确显示未接入，不会访问示例域名。
DUTY_URL = ""

# 必须与排班接口 teamName 的实际值一致；以下为通用示例岗位名。
DUTY_A_POST = "运维团队-值班A岗"
DUTY_DISPATCH_POST = "运维团队-值班调度"

# 环境变量 OPS_ROBOT_URL / OPS_ROBOT_GROUP_ID 优先于这里的配置。
ROBOT_URL = ""
ROBOT_GROUP_ID = ""

# 已按提供的 retCode="0000" 成功回执实现 site_adapters.verify_robot_response。
# 配置 OPS_ROBOT_RESPONSE_VERIFIER=模块名:函数名 时优先使用该函数。
ROBOT_RESPONSE_VERIFIER_CONFIGURED = True
