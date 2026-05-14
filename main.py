"""
AI 漫剧工作流 - 后端 v4.4
修复：数据库提交 / 分镜历史 / 图片按小说存储 / 下载TXT
"""
import asyncio, json, base64, re, hashlib, os, unicodedata
from pathlib import Path
from datetime import datetime
from fastapi import FastAPI, HTTPException, Query, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from pathlib import Path

from database import init_db, get_db
from config import load_config, normalize_api_base
from utils import now_str, _sse_event, parse_json_response
from models import GenerateRequest, StoryboardRequest, CharacterViewRequest

app = FastAPI(title="AI 漫剧")
BASE_DIR = Path(__file__).parent
CHAR_IMG_BASE = BASE_DIR / "static" / "images" / "characters"
CHAR_IMG_BASE.mkdir(parents=True, exist_ok=True)

def _clean_content(s: str) -> str:
    if not s: return ''
    m = re.match(r'^```(?:json)?\s*([\s\S]*?)```$', s.strip())
    inner = m.group(1).strip() if m else s.strip()
    try:
        obj = json.loads(inner)
        if isinstance(obj, str): return obj
        if isinstance(obj, dict):
            return obj.get('content') or obj.get('text') or inner
    except: pass
    return inner

def _to_pinyin_folder(title: str, run_id: int) -> str:
    """生成ASCII安全的文件夹名：run_id + 拼音/英文"""
    # 只保留ASCII字母数字和下划线
    safe = re.sub(r'[^\w]', '_', title)[:30]
    safe = re.sub(r'_+', '_', safe).strip('_')
    if not safe:
        safe = "novel"
    return f"{run_id}_{safe}"

def _get_char_img_dir(run_id: int) -> Path:
    """获取角色图片目录（按run_id分文件夹）"""
    # 先查找已有的文件夹
    for d in CHAR_IMG_BASE.iterdir():
        if d.is_dir() and d.name.startswith(f"{run_id}_"):
            return d
    # 没有则创建默认文件夹
    folder = CHAR_IMG_BASE / f"{run_id}_story"
    folder.mkdir(parents=True, exist_ok=True)
    return folder

def _create_char_img_dir(run_id: int, title: str) -> Path:
    """创建以小说名命名的图片文件夹"""
    folder_name = _to_pinyin_folder(title, run_id)
    folder = CHAR_IMG_BASE / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    # 如果旧文件夹存在且不同名，迁移文件
    for d in CHAR_IMG_BASE.iterdir():
        if d.is_dir() and d.name.startswith(f"{run_id}_") and d != folder:
            for f in d.iterdir():
                f.rename(folder / f.name)
            try: d.rmdir()
            except: pass
    return folder

def _safe_filename(name: str, role: str, suffix: str, ext: str) -> str:
    """生成 ASCII 安全的文件名"""
    ts = datetime.now().strftime("%Y%m%d%H%M%S")
    h = hashlib.md5(f"{name}{role}{ts}".encode()).hexdigest()[:6]
    return f"{h}_{ts}_{suffix}.{ext}"

init_db()

# ============================================================
# AI 调用
# ============================================================
async def call_ai(cfg: dict, messages: list, timeout: int = 300) -> str:
    return await _call_ai_with_retry(cfg, messages, timeout=timeout)

async def _call_ai_with_retry(cfg: dict, messages: list, max_retries: int = 3, timeout: int = 300) -> str:
    import httpx
    api_base = normalize_api_base(cfg["api_base"])
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    payload = {"model": cfg["model"], "messages": messages, "temperature": 0.88}
    last_error = None
    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(f"{api_base}/chat/completions", headers=headers, json=payload)
                if resp.status_code == 429:
                    retry_after = int(resp.headers.get("Retry-After", 2 ** attempt))
                    if attempt < max_retries - 1:
                        await asyncio.sleep(retry_after)
                        continue
                    raise Exception("API 限流，请稍后重试")
                if resp.status_code != 200:
                    try:
                        err = resp.json()
                        msg = err.get("error", {}).get("message", resp.text[:200])
                    except: msg = resp.text[:200]
                    raise Exception(f"API 错误：{msg}")
                return resp.json()["choices"][0]["message"]["content"]
        except httpx.TimeoutException:
            last_error = "请求超时"
            if attempt < max_retries - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            raise Exception("请求超时，请稍后重试")
        except httpx.ConnectError:
            last_error = f"无法连接到 {api_base}"
            if attempt < max_retries - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            raise Exception(f"无法连接到 {api_base}，请检查网络")
        except Exception as e:
            if "API 错误" in str(e) or "无法连接" in str(e) or "超时" in str(e) or "限流" in str(e): raise
            last_error = str(e)
            if attempt < max_retries - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            raise Exception(f"调用异常：{str(e)}")
    raise Exception(f"重试 {max_retries} 次后仍失败：{last_error}")

async def call_ai_stream(cfg: dict, messages: list, timeout: int = 300):
    import httpx
    api_base = normalize_api_base(cfg["api_base"])
    headers = {"Authorization": f"Bearer {cfg['api_key']}", "Content-Type": "application/json"}
    payload = {"model": cfg["model"], "messages": messages, "temperature": 0.88, "stream": True}
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", f"{api_base}/chat/completions", headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                body = await resp.aread()
                raise Exception(f"API 错误：{body[:200]}")
            async for line in resp.aiter_lines():
                if not line.startswith("data: "): continue
                data_str = line[6:]
                if data_str.strip() == "[DONE]": break
                try:
                    chunk = json.loads(data_str)
                    delta = chunk["choices"][0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield content
                except: pass

# ============================================================
# 故事大纲
# ============================================================
@app.post("/api/generate-outline")
async def generate_outline(req: GenerateRequest):
    config = load_config()
    ts = now_str()
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO runs (keywords, extra_instructions, status, created_at, updated_at) VALUES (?,?,'generating_outline',?,?)",
            (req.keywords, req.extra_instructions, ts, ts))
        run_id = cur.lastrowid

    async def event_stream():
        try:
            yield _sse_event("start", {"run_id": run_id})
            await asyncio.sleep(0)
            cfg = config["ai_outline"]
            user_msg = f"关键词：{req.keywords}"
            if req.extra_instructions:
                user_msg += f"\n\n额外要求：{req.extra_instructions}"
            full_content = ""
            chunk_buffer = ""
            async for token in call_ai_stream(cfg, [
                {"role": "system", "content": cfg["system_prompt"]},
                {"role": "user", "content": user_msg}
            ]):
                full_content += token
                chunk_buffer += token
                if len(chunk_buffer) > 150:
                    yield _sse_event("progress", {"content_length": len(full_content)})
                    await asyncio.sleep(0)
                    chunk_buffer = ""
            data = parse_json_response(full_content)
            if not data:
                data = {"title": req.keywords, "outline": full_content, "characters": [], "plot_points": []}
            with get_db() as conn:
                conn.execute(
                    "UPDATE runs SET outline_data=?, outline_title=?, status='outline_done', updated_at=? WHERE id=?",
                    (full_content, data.get("title", req.keywords), ts, run_id))
            yield _sse_event("done", {"run_id": run_id, "data": data})
            await asyncio.sleep(0)
        except Exception as e:
            with get_db() as conn:
                conn.execute("UPDATE runs SET status='error', error_message=?, updated_at=? WHERE id=?", (str(e), ts, run_id))
            yield _sse_event("error", {"message": str(e)})
            await asyncio.sleep(0)

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                           headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# ============================================================
# 完整故事
# ============================================================
@app.post("/api/generate-story")
async def generate_story(run_id: int = Query(...)):
    config = load_config()
    ts = now_str()
    with get_db() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row: raise HTTPException(404, "记录不存在")
    outline_raw = row["outline_data"] or ""
    if not outline_raw: raise HTTPException(400, "请先生成故事大纲")
    outline_data = parse_json_response(outline_raw)
    if not outline_data:
        outline_data = {"outline": outline_raw, "title": row["outline_title"] or row["keywords"]}
    keywords = row["keywords"]
    extra = row["extra_instructions"] or ""
    with get_db() as conn:
        conn.execute("UPDATE runs SET status='generating_story', updated_at=? WHERE id=?", (ts, run_id))

    async def event_stream():
        try:
            yield _sse_event("start", {"run_id": run_id})
            await asyncio.sleep(0)
            cfg = config["ai_story"]
            all_chapters = []
            for part in range(3):
                start_ch = part * 10 + 1
                end_ch = (part + 1) * 10
                yield _sse_event("progress", {"part": part + 1, "total_parts": 3, "message": f"正在生成第{start_ch}-{end_ch}章..."})
                await asyncio.sleep(0)
                if part == 0:
                    user_msg = f"关键词：{keywords}\n"
                    if extra: user_msg += f"额外要求：{extra}\n"
                    user_msg += f"\n大纲：\n{json.dumps(outline_data, ensure_ascii=False)}\n\n请生成第1-{end_ch}章。每章300-500字。"
                else:
                    prev = " ".join([ch.get("content", "")[:100] for ch in all_chapters[-3:]])
                    user_msg = f"关键词：{keywords}\n前文概要：{prev}\n\n请继续生成第{start_ch}-{end_ch}章。"
                part_content = ""
                async for token in call_ai_stream(cfg, [
                    {"role": "system", "content": cfg["system_prompt"]},
                    {"role": "user", "content": user_msg}
                ]):
                    part_content += token
                part_data = parse_json_response(part_content)
                if part_data and part_data.get("chapters"):
                    for ch in part_data["chapters"]:
                        ch["content"] = _clean_content(ch.get("content", ""))
                    all_chapters.extend(part_data["chapters"])
                else:
                    all_chapters.append({"title": f"第{start_ch}-{end_ch}章", "content": _clean_content(part_content)})
                yield _sse_event("part_done", {"part": part + 1, "chapters_count": len(all_chapters)})
                await asyncio.sleep(0)
            full_story_text = json.dumps({"title": outline_data.get("title", keywords), "chapters": all_chapters}, ensure_ascii=False)
            with get_db() as conn:
                conn.execute("UPDATE runs SET full_story=?, full_story_title=?, status='story_done', updated_at=? WHERE id=?",
                             (full_story_text, outline_data.get("title", keywords), ts, run_id))
            yield _sse_event("done", {"run_id": run_id, "title": outline_data.get("title", keywords), "chapters": all_chapters, "total": len(all_chapters)})
            await asyncio.sleep(0)
        except Exception as e:
            with get_db() as conn:
                conn.execute("UPDATE runs SET status='error', error_message=?, updated_at=? WHERE id=?", (str(e), ts, run_id))
            yield _sse_event("error", {"message": str(e)})
            await asyncio.sleep(0)

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                           headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

# ============================================================
# 分镜脚本（生成 + 自动拆分）
# ============================================================
@app.post("/api/generate-storyboard")
async def generate_storyboard(req: StoryboardRequest):
    config = load_config()
    ts = now_str()
    if not req.text.strip():
        raise HTTPException(400, "请输入文案内容")

    # 先创建记录，立即保存输入
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO runs (keywords, extra_instructions, status, storyboard_input, created_at, updated_at) VALUES (?,?,'generating_storyboard',?,?,?)",
            ("分镜脚本", req.text[:80], req.text, ts, ts))
        run_id = cur.lastrowid

    async def event_stream():
        try:
            yield _sse_event("start", {"run_id": run_id})
            await asyncio.sleep(0)
            cfg = config["ai_storyboard"]
            full_content = ""
            chunk_buffer = ""
            async for token in call_ai_stream(cfg, [
                {"role": "system", "content": cfg["system_prompt"]},
                {"role": "user", "content": f"请根据以下文案生成标准化分镜脚本：\n\n{req.text}"}
            ]):
                full_content += token
                chunk_buffer += token
                if len(chunk_buffer) > 150:
                    yield _sse_event("progress", {"content_length": len(full_content)})
                    await asyncio.sleep(0)
                    chunk_buffer = ""

            data = parse_json_response(full_content)
            if not data:
                data = {"scenes": [{"content": full_content}]}

            yield _sse_event("progress", {"content_length": len(full_content), "message": "正在拆分脚本..."})
            await asyncio.sleep(0)
            split_result = _split_scenes(data)

            # 保存到数据库
            with get_db() as conn:
                conn.execute(
                    "UPDATE runs SET storyboard_data=?, storyboard_splits=?, status='storyboard_done', keywords=?, updated_at=? WHERE id=?",
                    (full_content, json.dumps(split_result, ensure_ascii=False), f"分镜-{req.text[:40]}", ts, run_id))

            yield _sse_event("done", {"run_id": run_id, "data": data, "splits": split_result})
            await asyncio.sleep(0)
        except Exception as e:
            with get_db() as conn:
                conn.execute("UPDATE runs SET status='error', error_message=?, updated_at=? WHERE id=?", (str(e), ts, run_id))
            yield _sse_event("error", {"message": str(e)})
            await asyncio.sleep(0)

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                           headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

def _split_scenes(data: dict) -> dict:
    scenes = data.get("scenes", [])
    if not scenes:
        return {"title": data.get("title", "分镜脚本"), "total_segments": 0, "segments": []}
    segments = []
    current_seg = []
    current_duration = 0
    seg_index = 0
    for scene in scenes:
        dur_str = str(scene.get("duration", "3")).replace("s", "").replace("秒", "")
        try: dur = int(dur_str)
        except: dur = 3
        if current_duration + dur > 15 and current_seg:
            seg_index += 1
            segments.append(_build_segment(seg_index, current_seg, current_duration))
            current_seg = []
            current_duration = 0
        current_seg.append(scene)
        current_duration += dur
        if current_duration >= 10 and len(current_seg) >= 2:
            seg_index += 1
            segments.append(_build_segment(seg_index, current_seg, current_duration))
            current_seg = []
            current_duration = 0
    if current_seg:
        seg_index += 1
        segments.append(_build_segment(seg_index, current_seg, current_duration))
    return {"title": data.get("title", "分镜脚本"), "total_segments": len(segments), "segments": segments}

def _build_segment(index: int, scenes: list, duration: int) -> dict:
    seg_id = f"{index:07d}"
    combined_content = " ".join(s.get("content", "") for s in scenes)
    combined_dialogue = " ".join(s.get("dialogue", "") for s in scenes if s.get("dialogue"))
    combined_action = " ".join(s.get("action", "") for s in scenes if s.get("action"))
    combined_audio = " ".join(s.get("audio", "") for s in scenes if s.get("audio"))
    simplified = " ".join(combined_content.split())
    if len(simplified) > 200:
        simplified = simplified[:200] + "..."
    return {
        "segment_id": seg_id, "duration": f"{duration}s",
        "shot_types": ", ".join(s.get("shot_type", "") for s in scenes),
        "camera_movements": ", ".join(s.get("camera_movement", "") for s in scenes),
        "visual_prompt": simplified,
        "dialogue": combined_dialogue[:200] if combined_dialogue else "",
        "action": combined_action[:200] if combined_action else "",
        "audio": combined_audio[:200] if combined_audio else "",
        "scene_count": len(scenes), "scenes": scenes,
    }

@app.post("/api/split-storyboard")
async def split_storyboard(run_id: int = Query(...)):
    with get_db() as conn:
        row = conn.execute("SELECT id, storyboard_data, storyboard_splits FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row: raise HTTPException(404, f"记录不存在 (run_id={run_id})")
        sb_data = row["storyboard_data"] or ""
        if not sb_data: raise HTTPException(400, "请先生成分镜脚本")
    if row["storyboard_splits"]:
        try:
            cached = json.loads(row["storyboard_splits"])
            if cached.get("segments"): return cached
        except: pass
    parsed = parse_json_response(sb_data)
    if not parsed or not parsed.get("scenes"):
        raise HTTPException(400, "分镜脚本数据格式错误")
    result = _split_scenes(parsed)
    with get_db() as conn:
        conn.execute("UPDATE runs SET storyboard_splits=?, updated_at=? WHERE id=?",
                     (json.dumps(result, ensure_ascii=False), now_str(), run_id))
    return result

# ============================================================
# 人物三视图（生成 + 导入 + 替换 + 按小说存储）
# ============================================================
@app.post("/api/generate-character-image")
async def generate_character_image(req: CharacterViewRequest):
    config = load_config()
    cfg = config.get("gpt_image", {})
    api_key = cfg.get("api_key", "")
    if not api_key or api_key == "sk-your-openai-key-here":
        raise HTTPException(400, "GPT Image API 未配置")
    try:
        from openai import OpenAI
    except ImportError:
        raise HTTPException(500, "缺少 openai 库")
    api_base = cfg.get("api_base", "https://api.apiyi.com")
    if not api_base.endswith("/v1"):
        api_base = api_base.rstrip("/") + "/v1"

    prompt = f"""Character reference sheet, three views (front, side, back), full body.
Character: {req.character_name}, Role: {req.character_role}
Appearance: {req.appearance} Age: {req.age} Personality: {req.personality}
Style: anime/manga style, clean white background, consistent design, high detail"""

    try:
        client = OpenAI(api_key=api_key, base_url=api_base, timeout=600.0)
        response = await asyncio.to_thread(
            lambda: client.images.generate(
                model=cfg.get("model", "gpt-image-2"), prompt=prompt,
                size=cfg.get("size", "auto"), quality=cfg.get("quality", "medium"),
                output_format=cfg.get("output_format", "jpeg"),
                output_compression=cfg.get("output_compression", 92), n=1
            )
        )
        b64_data = response.data[0].b64_json
        if not b64_data:
            raise HTTPException(500, "API 未返回图片数据")

        img_bytes = base64.b64decode(b64_data)
        ext = cfg.get("output_format", "jpeg")

        # 按小说创建文件夹
        img_dir = _get_char_img_dir(req.run_id) if req.run_id > 0 else CHAR_IMG_BASE / "_temp"
        img_dir.mkdir(parents=True, exist_ok=True)

        # 删除旧图
        _delete_old_image_file(req.run_id, req.character_name, req.character_role)

        filename = _safe_filename(req.character_name, req.character_role, "AI", ext)
        img_path = img_dir / filename
        with open(img_path, "wb") as f:
            f.write(img_bytes)

        # 相对路径存数据库
        rel_url = f"/static/images/characters/{img_dir.name}/{filename}"
        if req.run_id > 0:
            _save_character_image(req.run_id, req.character_name, req.character_role, rel_url, "ai_generated")
        return {"image_url": rel_url, "character": req.character_name, "role": req.character_role}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"图片生成失败：{str(e)}")

@app.post("/api/import-character-image")
async def import_character_image(
    run_id: int = Form(...),
    character_name: str = Form(...),
    character_role: str = Form(...),
    file: UploadFile = File(...)
):
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(400, "文件大小不能超过10MB")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else "png"
    if ext not in ("png", "jpg", "jpeg", "webp", "gif"):
        raise HTTPException(400, "仅支持 png/jpg/jpeg/webp/gif 格式")

    # 按小说创建文件夹
    img_dir = _get_char_img_dir(run_id) if run_id > 0 else CHAR_IMG_BASE / "_temp"
    img_dir.mkdir(parents=True, exist_ok=True)

    # 删除旧图
    _delete_old_image_file(run_id, character_name, character_role)

    filename = _safe_filename(character_name, character_role, "import", ext)
    img_path = img_dir / filename
    with open(img_path, "wb") as f:
        f.write(content)

    rel_url = f"/static/images/characters/{img_dir.name}/{filename}"
    _save_character_image(run_id, character_name, character_role, rel_url, "imported")
    return {"image_url": rel_url, "character": character_name, "role": character_role, "message": "更新成功"}

@app.get("/api/character-images/{run_id}")
async def get_character_images(run_id: int):
    """获取角色图片列表（从文件系统扫描 + 数据库记录）"""
    img_dir = _get_char_img_dir(run_id)
    # 从数据库获取记录
    with get_db() as conn:
        row = conn.execute("SELECT character_images FROM runs WHERE id=?", (run_id,)).fetchone()
    db_images = []
    if row:
        try:
            db_images = json.loads(row["character_images"] or "[]")
        except: pass

    # 验证文件是否实际存在
    valid_images = []
    for img in db_images:
        url = img.get("image_url", "")
        # 从URL提取文件路径
        if url.startswith("/static/images/characters/"):
            rel_path = url[len("/static/images/characters/"):]
            file_path = CHAR_IMG_BASE / rel_path
            if file_path.exists():
                valid_images.append(img)

    return {"images": valid_images}

def _save_character_image(run_id: int, name: str, role: str, image_url: str, source: str):
    with get_db() as conn:
        row = conn.execute("SELECT character_images FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row: return
        try:
            images = json.loads(row["character_images"] or "[]")
        except:
            images = []
        images = [img for img in images if img.get("name") != name or img.get("role") != role]
        images.append({"name": name, "role": role, "image_url": image_url, "source": source, "created_at": now_str()})
        conn.execute("UPDATE runs SET character_images=?, updated_at=? WHERE id=?",
                     (json.dumps(images, ensure_ascii=False), now_str(), run_id))

def _delete_old_image_file(run_id: int, name: str, role: str):
    with get_db() as conn:
        row = conn.execute("SELECT character_images FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row: return
        try:
            images = json.loads(row["character_images"] or "[]")
            for img in images:
                if img.get("name") == name and img.get("role") == role:
                    url = img.get("image_url", "")
                    if url.startswith("/static/images/characters/"):
                        rel_path = url[len("/static/images/characters/"):]
                        file_path = CHAR_IMG_BASE / rel_path
                        if file_path.exists():
                            file_path.unlink()
        except: pass

# ============================================================
# 通用 API
# ============================================================
@app.get("/api/config-status")
async def config_status():
    try:
        cfg = load_config()
        def check(k): return bool(k and k != "sk-your-key-here")
        return {
            "ai_outline": {"model": cfg.get("ai_outline", {}).get("model", "?"), "ready": check(cfg.get("ai_outline", {}).get("api_key", ""))},
            "ai_story": {"model": cfg.get("ai_story", {}).get("model", "?"), "ready": check(cfg.get("ai_story", {}).get("api_key", ""))},
            "ai_storyboard": {"model": cfg.get("ai_storyboard", {}).get("model", "?"), "ready": check(cfg.get("ai_storyboard", {}).get("api_key", ""))},
            "gpt_image": {"model": cfg.get("gpt_image", {}).get("model", "?"), "ready": check(cfg.get("gpt_image", {}).get("api_key", ""))},
        }
    except Exception as e: return {"error": str(e)}

@app.get("/api/history")
async def get_history(limit: int = 20, offset: int = 0, search: str = "", status: str = "", type: str = ""):
    with get_db() as conn:
        where_clauses = []
        params = []
        if search:
            where_clauses.append("(keywords LIKE ? OR outline_title LIKE ? OR full_story_title LIKE ? OR storyboard_input LIKE ?)")
            s = f"%{search}%"
            params.extend([s, s, s, s])
        if status:
            where_clauses.append("status = ?")
            params.append(status)
        if type == "storyboard":
            where_clauses.append("storyboard_data != ''")
        elif type == "story":
            where_clauses.append("full_story != ''")
        elif type == "outline":
            where_clauses.append("outline_data != ''")
        where = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        rows = conn.execute(f"SELECT id,keywords,outline_title,full_story_title,novel_title,status,created_at,storyboard_input,character_images FROM runs {where} ORDER BY id DESC LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
        total = conn.execute(f"SELECT COUNT(*) FROM runs {where}", params).fetchone()[0]
        return {"total": total, "items": [dict(r) for r in rows]}

@app.get("/api/history/{run_id}")
async def get_history_detail(run_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row: raise HTTPException(404, "记录不存在")
        return dict(row)

@app.delete("/api/history/{run_id}")
async def delete_history(run_id: int):
    with get_db() as conn:
        conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
    return {"ok": True}

# ============================================================
# 场景图片构建
# ============================================================
@app.post("/api/scene-chat")
async def scene_chat(req: dict):
    """用户发送场景描述，AI生成图片"""
    message = (req.get("message") or "").strip()
    session_id = (req.get("session_id") or "default").strip()
    if not message:
        raise HTTPException(400, "请输入场景描述")

    config = load_config()
    cfg = config.get("gpt_image", {})
    api_key = cfg.get("api_key", "")
    if not api_key or api_key == "sk-your-openai-key-here":
        raise HTTPException(400, "GPT Image API 未配置")

    try:
        from openai import OpenAI
    except ImportError:
        raise HTTPException(500, "缺少 openai 库")

    api_base = cfg.get("api_base", "https://api.apiyi.com")
    if not api_base.endswith("/v1"):
        api_base = api_base.rstrip("/") + "/v1"

    ts = now_str()

    # 保存用户消息
    with get_db() as conn:
        conn.execute(
            "INSERT INTO scene_messages (session_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
            (session_id, message, ts))

    # 构建 prompt
    ai_prompt = f"Cinematic scene, 16:9 aspect ratio, {message}, high quality, detailed, photorealistic, 4K"

    try:
        client = OpenAI(api_key=api_key, base_url=api_base, timeout=600.0)
        response = await asyncio.to_thread(
            lambda: client.images.generate(
                model=cfg.get("model", "gpt-image-2"),
                prompt=ai_prompt,
                size="1024x1024",
                quality=cfg.get("quality", "medium"),
                output_format=cfg.get("output_format", "jpeg"),
                output_compression=cfg.get("output_compression", 92),
                n=1
            )
        )
        b64_data = response.data[0].b64_json
        if not b64_data:
            raise Exception("API 未返回图片数据")

        img_bytes = base64.b64decode(b64_data)
        ext = cfg.get("output_format", "jpeg")
        ts_str = datetime.now().strftime("%Y%m%d%H%M%S")
        h = hashlib.md5(f"{message}{ts_str}".encode()).hexdigest()[:6]
        filename = f"scene_{ts_str}_{h}.{ext}"
        scene_dir = BASE_DIR / "static" / "images" / "scenes"
        scene_dir.mkdir(parents=True, exist_ok=True)
        img_path = scene_dir / filename
        with open(img_path, "wb") as f:
            f.write(img_bytes)

        image_url = f"/static/images/scenes/{filename}"

        # 保存AI回复
        with get_db() as conn:
            conn.execute(
                "INSERT INTO scene_messages (session_id, role, content, image_url, prompt, created_at) VALUES (?, 'assistant', ?, ?, ?, ?)",
                (session_id, message, image_url, ai_prompt, ts))

        return {"image_url": image_url, "message": message, "prompt": ai_prompt}

    except HTTPException:
        raise
    except Exception as e:
        # 保存错误消息
        with get_db() as conn:
            conn.execute(
                "INSERT INTO scene_messages (session_id, role, content, created_at) VALUES (?, 'error', ?, ?)",
                (session_id, f"生成失败：{str(e)}", ts))
        raise HTTPException(500, f"图片生成失败：{str(e)}")

@app.get("/api/scene-history")
async def get_scene_history(session_id: str = "default", limit: int = 100):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM scene_messages WHERE session_id=? ORDER BY id ASC LIMIT ?",
            (session_id, limit)
        ).fetchall()
        return {"messages": [dict(r) for r in rows]}

@app.delete("/api/scene-message/{msg_id}")
async def delete_scene_message(msg_id: int):
    with get_db() as conn:
        # 先获取消息，删除关联的图片文件
        row = conn.execute("SELECT image_url FROM scene_messages WHERE id=?", (msg_id,)).fetchone()
        if row and row["image_url"]:
            url = row["image_url"]
            if url.startswith("/static/images/scenes/"):
                rel = url[len("/static/images/scenes/"):]
                fpath = BASE_DIR / "static" / "images" / "scenes" / rel
                if fpath.exists():
                    fpath.unlink()
        conn.execute("DELETE FROM scene_messages WHERE id=?", (msg_id,))
    return {"ok": True}

@app.get("/api/scene-sessions")
async def get_scene_sessions():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT session_id, COUNT(*) as msg_count, MAX(created_at) as last_at FROM scene_messages GROUP BY session_id ORDER BY last_at DESC"
        ).fetchall()
        return {"sessions": [dict(r) for r in rows]}

@app.delete("/api/scene-session/{session_id}")
async def delete_scene_session(session_id: str):
    with get_db() as conn:
        # 删除关联图片
        rows = conn.execute("SELECT image_url FROM scene_messages WHERE session_id=? AND image_url != ''", (session_id,)).fetchall()
        for r in rows:
            url = r["image_url"]
            if url.startswith("/static/images/scenes/"):
                rel = url[len("/static/images/scenes/"):]
                fpath = BASE_DIR / "static" / "images" / "scenes" / rel
                if fpath.exists():
                    fpath.unlink()
        conn.execute("DELETE FROM scene_messages WHERE session_id=?", (session_id,))
    return {"ok": True}

# 静态文件 & 页面路由
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

@app.get("/")
async def index():
    return FileResponse(str(BASE_DIR / "static" / "index.html"))
@app.get("/novel/{run_id}")
async def novel_page(run_id: int):
    return FileResponse(str(BASE_DIR / "static" / "novel.html"))
@app.get("/storyboard")
async def storyboard_page():
    return FileResponse(str(BASE_DIR / "static" / "storyboard.html"))
@app.get("/characters/{run_id}")
async def character_page(run_id: int):
    return FileResponse(str(BASE_DIR / "static" / "characters.html"))

@app.get("/scene-builder")
async def scene_builder_page():
    return FileResponse(str(BASE_DIR / "static" / "scene-builder.html"))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8899, reload=True)
