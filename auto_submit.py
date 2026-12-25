import re
import json
import time
from pathlib import Path
from datetime import datetime, date

from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError
)

# =====================================================
# 1. 基本配置
# =====================================================

# 当前 Python 程序所在目录
BASE_DIR = Path(__file__).resolve().parent

# 教案目录
LESSON_DIR = BASE_DIR / "lesson_files"

# 浏览器数据目录
BROWSER_DIR = BASE_DIR / "browser_data"

# 日志目录
LOG_DIR = BASE_DIR / "logs"

FORM_URL = (
    "https://office.chaoxing.com/apps/forms/web/apply.html"
    "?formType=1&id=16355&aprvAppId=16355"
    "&pageEnc=532ade10fd9cec6e31ef1dc03a25c8af"
    "&fidEnc=a6bca1c090cad1bd"
    "&s=ed3b438af04df7a377c5720564dc29cb"
    "&uuid=8d203e68f02e4bceb5bb4c06521a736f"
)

APPROVER_NAME = "李华"
APPROVER_DEPT = "财经商贸系"

# 每隔多少秒扫描一次目录
SCAN_INTERVAL = 60

# 首次运行时使用可视化浏览器
HEADLESS = False

# =====================================================
# 2. 初始化目录
# =====================================================

for folder in [LESSON_DIR, BROWSER_DIR, LOG_DIR]:
    folder.mkdir(parents=True, exist_ok=True)

PROCESSED_FILE = LOG_DIR / "processed.json"


def load_processed():
    if PROCESSED_FILE.exists():
        return json.loads(
            PROCESSED_FILE.read_text(encoding="utf-8")
        )
    return {}


def save_processed(data):
    PROCESSED_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )


# =====================================================
# 3. 解析教案文件名
# =====================================================

def parse_lesson_filename(file_path):
    """
    格式：
    01_第一周_JavaScript程序设计(上)_JavaScript基础_2026-12-24.docx
    """

    path = Path(file_path)
    parts = path.stem.split("_")

    if len(parts) < 5:
        raise ValueError(
            f"文件名格式不正确：{path.name}"
        )

    seq = parts[0]
    week = parts[1]
    subject = parts[2]
    topic = "_".join(parts[3:-1])
    date_text = parts[-1]

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text):
        raise ValueError(
            f"文件名日期格式错误：{path.name}"
        )

    target_date = datetime.strptime(
        date_text, "%Y-%m-%d"
    ).date()

    return {
        "seq": seq,
        "week": week,
        "subject": subject,
        "topic": topic,
        "date": target_date,
        "file": path
    }


# =====================================================
# 4. 通用辅助函数
# =====================================================

def wait_page(page):
    page.wait_for_load_state(
        "domcontentloaded",
        timeout=30000
    )


def get_widget_region(page, label):
    """
    根据表单字段标题查找对应区域。
    """

    regions = page.locator(".widget-region")

    for i in range(regions.count()):
        region = regions.nth(i)

        try:
            text = region.inner_text(timeout=2000)
            if label in text:
                return region
        except Exception:
            continue

    raise RuntimeError(
        f"没有找到表单区域：{label}"
    )


def fill_widget(page, label, value):
    """
    填写学科、周次等普通输入框。
    """

    region = get_widget_region(page, label)

    inputs = region.locator(
        "input:not([type=file]), textarea"
    )

    if inputs.count() == 0:
        raise RuntimeError(
            f"{label} 区域没有找到输入框"
        )

    target = inputs.first

    target.fill(value)

    print(f"已填写 {label}：{value}")


# =====================================================
# 5. 设置提交日期
# =====================================================

def get_calendar_header(page):
    """
    获取 Element Plus 日历当前年月。
    """

    panel = page.locator(
        ".el-picker-panel:visible"
    ).last

    labels = panel.locator(
        ".el-date-picker__header-label"
    )

    if labels.count() < 2:
        raise RuntimeError("无法读取日历年月")

    year_text = labels.nth(0).inner_text()
    month_text = labels.nth(1).inner_text()

    year_match = re.search(r"\d+", year_text)
    month_match = re.search(r"\d+", month_text)

    if not year_match or not month_match:
        raise RuntimeError("日历年月格式无法识别")

    return int(year_match.group()), int(month_match.group())


def set_submit_date(page, target_date):
    """
    使用日历组件选择日期。
    不直接修改只读输入框。
    """

    region = get_widget_region(page, "提交日期")

    date_input = region.locator(
        "input.el-input__inner[readonly]"
    )

    if date_input.count() == 0:
        date_input = region.locator(
            "input[placeholder='年-月-日']"
        )

    if date_input.count() == 0:
        raise RuntimeError("没有找到提交日期控件")

    date_input.last.click()

    panel = page.locator(
        ".el-picker-panel:visible"
    ).last

    panel.wait_for(state="visible")

    # 通过月份导航到目标年月
    for _ in range(240):
        year, month = get_calendar_header(page)

        current_value = year * 12 + month
        target_value = (
            target_date.year * 12 + target_date.month
        )

        if current_value == target_value:
            break

        if current_value > target_value:
            panel.locator(
                'button[aria-label="上个月"]'
            ).click()
        else:
            panel.locator(
                'button[aria-label="下个月"]'
            ).click()

        page.wait_for_timeout(100)

    else:
        raise RuntimeError("日历无法切换到目标年月")

    # 只选择当前月份的有效日期
    day = str(target_date.day)

    cells = panel.locator(
        ".el-date-table td.available"
    )

    selected = None

    for i in range(cells.count()):
        cell = cells.nth(i)

        classes = cell.get_attribute("class") or ""

        if "prev-month" in classes or "next-month" in classes:
            continue

        text = cell.locator(
            ".el-date-table-cell__text"
        )

        if text.count() and text.inner_text().strip() == day:
            selected = cell
            break

    if selected is None:
        raise RuntimeError(
            f"没有找到日期：{target_date}"
        )

    selected.click()

    page.wait_for_timeout(300)

    print(f"已选择提交日期：{target_date}")


# =====================================================
# 6. 上传教案附件
# =====================================================

def upload_lesson(page, file_path):
    file_input = page.locator("#file5")

    if file_input.count() != 1:
        raise RuntimeError(
            "没有找到唯一的文件上传控件 #file5"
        )

    file_input.set_input_files(str(file_path))

    print(f"已选择附件：{file_path.name}")



# =====================================================
# 7. 选择审批人李华
# =====================================================

def select_approver(page):

    # -------------------------------------------------
    # 1. 精确定位“审批人”区域
    # -------------------------------------------------
    approver_region = page.locator(
        ".aprv_step_per"
    ).filter(
        has=page.locator('h6[title="审批人"]')
    )

    if approver_region.count() != 1:
        raise RuntimeError(
            f"审批人区域数量异常：{approver_region.count()}"
        )

    # 只在审批人区域中查找添加按钮
    add_button = approver_region.locator(
        '.g_addLead[aria-label="添加审批人"]'
    )

    if add_button.count() != 1:
        raise RuntimeError(
            f"添加审批人按钮数量异常：{add_button.count()}"
        )

    add_button.click()

    print("已点击添加审批人按钮")

    # -------------------------------------------------
    # 2. 定位人员选择弹窗
    # -------------------------------------------------
    dialog = page.locator(
        '.organize-user__pop[role="dialog"]'
    )

    dialog.wait_for(
        state="visible",
        timeout=10000
    )

    # -------------------------------------------------
# 3. 选择指定部门：财经商贸系
# -------------------------------------------------

    # 先定位部门名称
    dept_name = dialog.locator(
        ".organize-user__org-name"
    ).filter(
        has_text=APPROVER_DEPT
    )

    # 等待部门列表加载
    dept_name.first.wait_for(
        state="visible",
        timeout=10000
    )

    if dept_name.count() != 1:
        raise RuntimeError(
            f"部门 {APPROVER_DEPT} 匹配数量异常："
            f"{dept_name.count()}"
        )

    # 从部门名称向上找到部门节点
    dept_item = dept_name.locator(
        "xpath=../.."
    )

    dept_item.click()

    print(f"已选择部门：{APPROVER_DEPT}")

    # -------------------------------------------------
    # 4. 搜索审批人姓名
    # -------------------------------------------------
    search_input = dialog.locator(
        "input.search-input__content"
    )

    search_input.wait_for(
        state="visible",
        timeout=10000
    )

    search_input.fill(APPROVER_NAME)

    print(f"已输入审批人姓名：{APPROVER_NAME}")

    # -------------------------------------------------
    # 5. 等待搜索结果加载
    # -------------------------------------------------
    page.wait_for_function(
        """(args) => {
            return [...document.querySelectorAll(
                '.organize-user__info'
            )].some(el => {
                const name = el.querySelector(
                    '.organize-user__info-name'
                );
                const dept = el.querySelector(
                    '.organize-user__info-dept'
                );

                return name &&
                       dept &&
                       name.textContent.trim() === args.name &&
                       dept.textContent.trim() === args.dept;
            });
        }""",
        arg={
            "name": APPROVER_NAME,
            "dept": APPROVER_DEPT
        },
        timeout=15000
    )

    # -------------------------------------------------
    # 6. 精确匹配姓名和部门
    # -------------------------------------------------
    people = dialog.locator(
        ".organize-user__info"
    )

    matches = []

    for i in range(people.count()):
        person = people.nth(i)

        name = person.locator(
            ".organize-user__info-name"
        ).inner_text().strip()

        dept = person.locator(
            ".organize-user__info-dept"
        ).inner_text().strip()

        if name == APPROVER_NAME and dept == APPROVER_DEPT:
            matches.append(person)

    if len(matches) != 1:
        raise RuntimeError(
            f"没有找到唯一的 {APPROVER_NAME}"
            f"（{APPROVER_DEPT}），匹配数量：{len(matches)}"
        )

    # 点击人员条目
    matches[0].click()

    print(
        f"已选中审批人：{APPROVER_NAME}"
        f"（{APPROVER_DEPT}）"
    )

    # -------------------------------------------------
    # 7. 点击弹窗中的确定按钮
    # -------------------------------------------------
    confirm = dialog.get_by_role(
        "button",
        name="确定",
        exact=True
    )

    if confirm.count() != 1:
        raise RuntimeError(
            f"人员选择弹窗中的确定按钮数量异常："
            f"{confirm.count()}"
        )

    confirm.click()

    # 等待弹窗关闭
    dialog.wait_for(
        state="hidden",
        timeout=10000
    )

    print(
        f"已确认选择审批人：{APPROVER_NAME}"
        f"（{APPROVER_DEPT}）"
    )

    # -------------------------------------------------
    # 8. 检查审批人区域是否已经添加成功
    # -------------------------------------------------
    page.wait_for_timeout(500)

    approver_text = approver_region.inner_text()

    if APPROVER_NAME not in approver_text:
        raise RuntimeError(
            f"审批人添加后未能在审批人区域找到：{APPROVER_NAME}"
        )

    print("审批人添加成功，已通过页面检查。")



# =====================================================
# 8. 自动填写一份教案
# =====================================================


def fill_one_lesson(page, info):
    file_path = info["file"]

    print("\n" + "=" * 55)
    print(f"开始处理：{file_path.name}")
    print("=" * 55)

    print("\n========== 页面检测 ==========")

    print("当前页面 URL：", page.url)
    print("当前页面标题：", page.title())

    if "chaoxing.com" not in page.url:
        raise RuntimeError("当前页面不是超星页面")

    # 如果页面尚未打开表单，则导航
    if "apply.html" not in page.url:
        page.goto(FORM_URL)
        wait_page(page)

    # 日期
    set_submit_date(page, info["date"])

    # 学科
    fill_widget(page, "学科", info["subject"])

    # 周次
    fill_widget(
        page,
        "提交第几周的教案",
        info["week"]
    )

    # 附件
    upload_lesson(page, file_path)

    # 审批人
    select_approver(page)

    print("\n自动填写已完成。")
    print("备注留空。")

    # 检查页面按钮
    print("\n========== 页面按钮信息 ==========")

    buttons = page.locator("button")

    for i in range(buttons.count()):
        btn = buttons.nth(i)

        print(
            f"按钮{i}: "
            f"文本={btn.inner_text().strip()!r}, "
            f"type={btn.get_attribute('type')}, "
            f"class={btn.get_attribute('class')}, "
            f"disabled={btn.is_disabled()}"
        )

    # 检查提示弹窗
    notice_button = page.get_by_role(
        "button",
        name="我知道了",
        exact=True
    )

    print("\n========== 提示弹窗检查 ==========")
    print("按钮数量：", notice_button.count())

    if notice_button.count() > 0:
        print("是否可见：", notice_button.first.is_visible())

        if notice_button.first.is_visible():
            print(
                "所在区域：",
                notice_button.first.locator(
                    "xpath=../.."
                ).inner_text()
            )

    # 检查提交按钮
    submit_button = page.locator(
        "button.appyl_btm_submit"
    )

    print("\n========== 提交按钮详细信息 ==========")

    count = submit_button.count()
    print("按钮数量：", count)

    if count != 1:
        raise RuntimeError(
            f"提交按钮数量异常：{count}"
        )

    print("按钮文本：", submit_button.inner_text())
    print("是否可见：", submit_button.is_visible())
    print("是否禁用：", submit_button.is_disabled())

    print("\n========== 提交按钮所在区域 ==========")

    print(
        submit_button.evaluate(
            "(el) => el.parentElement.outerHTML"
        )
    )


def submit_lesson(page):
    """
    自动提交教案，并检查提交成功提示。
    """

    print("\n========== 开始自动提交 ==========")

    submit_button = page.locator(
        ".apply_bottom_btns button.appyl_btm_submit"
    )

    if submit_button.count() != 1:
        raise RuntimeError("没有找到唯一的提交按钮")

    if not submit_button.is_visible():
        raise RuntimeError("提交按钮不可见")

    if submit_button.is_disabled():
        raise RuntimeError("提交按钮当前不可用")

    print("已确认提交按钮，准备提交。")

    # 点击提交
    submit_button.click()

    print("已点击提交按钮，等待服务器响应……")

    # 等待页面出现明确的提交成功提示
    success_text = page.get_by_text(
        "提交成功",
        exact=True
    )

    try:
        success_text.wait_for(
            state="visible",
            timeout=30000
        )
    except PlaywrightTimeoutError:
        raise RuntimeError(
            "等待30秒仍未检测到提交成功提示，"
            "请检查浏览器，不能标记为已处理。"
        )

    print("\n提交成功！")
    print("已检测到超星页面的“提交成功”提示。")

    return True


# =====================================================
# 9. 主程序
# =====================================================

def main():

    print("超星教案自动填写程序启动")
    print("最终提交必须由你本人完成。")

    processed = load_processed()

    # -------------------------------------------------
    # 1. 启动 Playwright 和持久化浏览器
    # -------------------------------------------------
    with sync_playwright() as p:

        context = p.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_DIR),
            headless=HEADLESS,
            viewport={
                "width": 1440,
                "height": 900
            },
            accept_downloads=True
        )

        page = (
            context.pages[0]
            if context.pages
            else context.new_page()
        )

        # -------------------------------------------------
        # 2. 打开超星教案表单
        # -------------------------------------------------
        print("\n正在打开超星教案表单...")

        page.goto(FORM_URL)
        wait_page(page)

        # -------------------------------------------------
        # 3. 检查登录状态
        # -------------------------------------------------
        print("\n========== 检查登录状态 ==========")

        try:

            page.locator("#file5").wait_for(
                state="attached",
                timeout=10000
            )

            print("检测到已登录，可以直接开始处理教案。")

        except PlaywrightTimeoutError:

            print("尚未检测到教案表单，可能需要登录。")
            print("请在浏览器中手动完成登录。")

            input("登录完成后，按回车继续...")

            # 登录后重新打开教案表单
            page.goto(FORM_URL)
            wait_page(page)

            page.locator("#file5").wait_for(
                state="attached",
                timeout=30000
            )

            print("登录成功，教案表单已加载。")

        # -------------------------------------------------
        # 4. 循环扫描当天的教案
        # -------------------------------------------------
        print("\n========== 开始扫描教案目录 ==========")

        while True:

            
            today = date.today()

            print("\n" + "=" * 55)
            print(f"今天的日期：{today}")
            print("开始检查教案文件……")
            print("=" * 55)

            files = sorted(LESSON_DIR.glob("*.docx"))
            due_lessons = []

            for file_path in files:
                try:
                    info = parse_lesson_filename(file_path)
                    key = file_path.name

                    # 已经成功提交的文件，不再操作
                    if key in processed:
                        print(f"已提交，跳过：{file_path.name}")
                        continue

                    # 日期不是今天，一律不操作
                    if info["date"] != today:
                        print(
                            f"日期不匹配，跳过：{file_path.name}"
                            f"（文件日期：{info['date']}）"
                        )
                        continue

                    # 只有日期等于今天，才加入待处理列表
                    due_lessons.append(info)

                except Exception as e:
                    print(f"文件解析失败，跳过：{file_path.name}，{e}")

            if not due_lessons:
                print("\n今天没有需要提交的教案。")
                time.sleep(SCAN_INTERVAL)
                continue


            # ---------------------------------------------
            # 解析教案文件
            # ---------------------------------------------
            for file_path in files:

                try:

                    info = parse_lesson_filename(
                        file_path
                    )

                    key = file_path.name

                    # 已处理的文件不再处理
                    if key in processed:
                        continue

                    # 跳过过期文件
                    if info["date"] < today:

                        print(
                            f"跳过过期文件：{file_path.name}"
                        )

                        continue

                    # 只处理今天的文件
                    if info["date"] == today:

                        due_lessons.append(info)

                except Exception as e:

                    print(
                        f"文件解析失败：{file_path.name}，{e}"
                    )

            # ---------------------------------------------
            # 今天没有待处理教案
            # ---------------------------------------------
            if not due_lessons:

                print(
                    f"\n{datetime.now():%Y-%m-%d %H:%M:%S}"
                    "：今天没有待处理教案。"
                )

                time.sleep(SCAN_INTERVAL)

                continue

            # ---------------------------------------------
            # 逐份处理教案
            # ---------------------------------------------
            for info in due_lessons:

                key = info["file"].name

                try:

                    # 自动填写教案
                    # 自动填写
                    fill_one_lesson(page, info)

                    # 自动提交
                    submit_lesson(page)

                    # 只有提交成功才记录
                    processed[key] = {
                        "date": str(info["date"]),
                        "processed_at": datetime.now().isoformat(
                            timespec="seconds"
                        )
                    }

                    save_processed(processed)

                    print(f"已记录成功提交：{key}")

                    # -------------------------------------
                    # 退出程序
                    # -------------------------------------
                    if choice == "q":

                        print("程序退出。")

                        return

                    # -------------------------------------
                    # 保存处理记录
                    # -------------------------------------
                    if choice == "y":

                        processed[key] = {
                            "date": str(info["date"]),
                            "processed_at": datetime.now().isoformat(
                                timespec="seconds"
                            )
                        }

                        save_processed(processed)

                        print("已记录人工处理状态。")

                    else:

                        print("暂不标记该文件。")

                    # -------------------------------------
                    # 返回表单页面，准备下一份教案
                    # -------------------------------------
                    print("\n正在返回教案表单...")

                    page.goto(FORM_URL)
                    wait_page(page)

                    page.locator("#file5").wait_for(
                        state="attached",
                        timeout=30000
                    )

                except Exception as e:

                    print(f"\n处理失败：{e}")

                    print(
                        "程序已停止当前文件处理，"
                        "请检查浏览器页面。"
                    )

                    input(
                        "处理完成后按回车继续扫描，"
                        "或关闭窗口退出："
                    )

                    # 尝试恢复到教案表单
                    try:

                        page.goto(FORM_URL)
                        wait_page(page)

                        page.locator("#file5").wait_for(
                            state="attached",
                            timeout=30000
                        )

                        print("已恢复教案表单页面。")

                    except Exception as recovery_error:

                        print(
                            f"页面恢复失败：{recovery_error}"
                        )

                        input(
                            "请检查浏览器，"
                            "恢复登录和表单页面后按回车继续："
                        )

            # 本轮处理完成，稍后重新扫描
            time.sleep(2)


if __name__ == "__main__":
    main()
