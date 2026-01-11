#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
作者: wjh
创建日期: 2025年
版权所有 Copyright (c) 2025 wjh

许可证: CC BY-NC-ND 4.0
完整许可证请参阅项目根目录下的 LICENSE 文件。
允许非商业使用，需署名。
禁止商业用途。
"""

import os
import sys
import json
import csv
import random
import datetime
import time
import subprocess
from multiprocessing import Pool, cpu_count, Manager
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Tuple, Optional, Any, Callable
import requests
from dataclasses import dataclass
import queue
from threading import Thread

BOOK_DIR = "./books"
DATA_DIR = "./data"
WRONG_BOOK_DIR = "./wrong_books"
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "YOURS_API_KEY")
DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DAILY_NEW_WORDS = 10
REVIEW_INTERVALS = [1, 3, 7, 15, 30]
JUDGE_PROCESSES = min(5, cpu_count())

os.makedirs(BOOK_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(WRONG_BOOK_DIR, exist_ok=True)

@dataclass
class Word:
    word: str
    meaning: str
    phonetic: str = ""
    example: str = ""

def clear_screen():
    os.system('cls' if os.name == 'nt' else 'clear')

def print_progress(current, total, prefix="", suffix="", bar_length=30):
    percent = float(current) / total
    arrow = '#' * int(round(percent * bar_length))
    spaces = ' ' * (bar_length - len(arrow))
    sys.stdout.write(f"\r{prefix}[{arrow}{spaces}] {current}/{total} {suffix}")
    sys.stdout.flush()

def load_book_csv(book_path: str) -> List[Word]:
    words = []
    try:
        with open(book_path, 'r', encoding='utf-8-sig') as f:
            sample = f.read(1024)
            f.seek(0)
            sniffer = csv.Sniffer()
            delimiter = sniffer.sniff(sample).delimiter
            
            reader = csv.DictReader(f, delimiter=delimiter)
            for row in reader:
                row_lower = {k.lower(): v for k, v in row.items()}
                
                word_str = row_lower.get('word', '').strip()
                meaning_str = row_lower.get('meaning', '').strip()
                
                if not word_str or not meaning_str:
                    values = list(row.values())
                    if len(values) >= 2:
                        word_str = values[0].strip()
                        meaning_str = values[1].strip()
                
                if word_str and meaning_str:
                    words.append(Word(
                        word=word_str,
                        meaning=meaning_str,
                        phonetic=row_lower.get('phonetic', '').strip(),
                        example=row_lower.get('example', '').strip()
                    ))
    except Exception as e:
        print(f"加载词书时出错: {e}")
        try:
            with open(book_path, 'r', encoding='utf-8-sig') as f:
                reader = csv.reader(f)
                for i, row in enumerate(reader):
                    if len(row) >= 2:
                        words.append(Word(
                            word=row[0].strip(),
                            meaning=row[1].strip(),
                            phonetic=row[2].strip() if len(row) > 2 else "",
                            example=row[3].strip() if len(row) > 3 else ""
                        ))
        except Exception as e2:
            print(f"后备方案也失败: {e2}")
    
    return words

def save_record(book_name: str, record: Dict):
    record_path = os.path.join(DATA_DIR, f"{book_name}.record.json")
    with open(record_path, 'w', encoding='utf-8') as f:
        json.dump(record, f, indent=2, ensure_ascii=False)

def load_record(book_name: str) -> Dict:
    record_path = os.path.join(DATA_DIR, f"{book_name}.record.json")
    if os.path.exists(record_path):
        with open(record_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    else:
        return {

            "book_name": book_name,
            "records": {},  
            "next_new_index": 0,
            "daily_new": DAILY_NEW_WORDS
        }

def get_today_tasks(book: List[Word], record: Dict) -> Tuple[List[Word], List[Word]]:
    """获取今日新学单词和复习单词"""
    today = datetime.date.today().isoformat()
    new_words = []
    review_words = []
    
    next_idx = record.get("next_new_index", 0)
    daily_new = record.get("daily_new", DAILY_NEW_WORDS)
    for i in range(next_idx, min(next_idx + daily_new, len(book))):
        new_words.append(book[i])
    
    for word_info in book:
        word = word_info.word
        word_record = record.get("records", {}).get(word, {})
        next_review = word_record.get("next_review")
        if next_review == today:
            review_words.append(word_info)
    
    return new_words, review_words

def get_all_review_words(book: List[Word], record: Dict) -> List[Word]:
    today = datetime.date.today().isoformat()
    review_words = []
    
    for word_info in book:
        word = word_info.word
        word_record = record.get("records", {}).get(word, {})
        next_review = word_record.get("next_review")
        if next_review and next_review <= today:
            review_words.append(word_info)
    
    return review_words

def update_review_schedule(word: str, record: Dict, correct: bool):
    if "records" not in record:
        record["records"] = {}
    
    if word not in record["records"]:
        record["records"][word] = {
            "strength": 0,
            "last_review": "",
            "next_review": "",
            "review_count": 0,
            "correct_count": 0,
            "wrong_count": 0
        }
    
    r = record["records"][word]
    r["review_count"] += 1
    
    if correct:
        r["correct_count"] += 1
        r["strength"] = min(r["strength"] + 1, len(REVIEW_INTERVALS) - 1)
    else:
        r["wrong_count"] += 1
        r["strength"] = max(r["strength"] - 1, 0)
    
    interval = REVIEW_INTERVALS[r["strength"]]
    next_date = datetime.date.today() + datetime.timedelta(days=interval)
    r["last_review"] = datetime.date.today().isoformat()
    r["next_review"] = next_date.isoformat()

def judge_translation_single(user: str, correct: str, api_key: str) -> str:
    prompt = f"""请判断以下两个答案的意思是否大致一致。
句子1（用户输入）：{user}
句子2（标准答案）：{correct}

注意：
1. 允许同义词替换，只要核心意思一致即可
2. 允许简略表达，只要不改变原意即可
3. 如果用户输入的是单个单词或短语，标准答案是解释，只要用户输入正确表达了标准答案的核心意思即可，不必太严格

如果意思一致，请回答"是"；否则回答"否"。只需回答"是"或"否"。（需要且仅需要回答一个字，注意！这很重要）"""
    
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }
    
    data = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 10
    }
    
    try:
        response = requests.post(DEEPSEEK_API_URL, headers=headers, json=data, timeout=120)
        response.raise_for_status()
        result = response.json()["choices"][0]["message"]["content"].strip()

        return result if result in ("是", "否") else "否"
    except Exception as e:
        print(f"API调用失败: {e}")
        return "否"  

def judge_translation_parallel(user: str, correct: str, api_key: str) -> bool:
    """多进程并行判题，返回True/False"""
    if not api_key:
        print("警告：未提供API密钥，跳过判题")
        return False
    
    args = [(user, correct, api_key) for _ in range(JUDGE_PROCESSES)]
    
    with Pool(processes=JUDGE_PROCESSES) as pool:
        results = pool.starmap(judge_translation_single, args)
    
    yes_count = results.count("是")
    no_count = results.count("否")
    
    if yes_count != no_count and (yes_count + no_count) < JUDGE_PROCESSES + 2:
        extra_args = [(user, correct, api_key) for _ in range(2)]
        with Pool(processes=2) as pool:
            extra_results = pool.starmap(judge_translation_single, extra_args)
        results.extend(extra_results)
        yes_count = results.count("是")
        no_count = results.count("否")
    
    return yes_count > no_count

class AsyncJudgeManager:
    
    def __init__(self, api_key: str, max_workers: int = JUDGE_PROCESSES):
        self.api_key = api_key
        self.max_workers = max_workers
        self.results = {}
        self.pending_tasks = {}
        self.lock = Manager().Lock()
        self.thread_pool = None
        
    def start(self):
        if self.api_key and not self.thread_pool:
            self.thread_pool = ThreadPoolExecutor(max_workers=self.max_workers)
    
    def submit_judge(self, task_id: str, user_answer: str, correct_answer: str):
        if not self.api_key:
            self.results[task_id] = False
            return
        
        if not self.thread_pool:
            self.start()
        
        future = self.thread_pool.submit(
            self._judge_wrapper,
            user_answer, correct_answer, self.api_key
        )
        self.pending_tasks[task_id] = future
    
    def _judge_wrapper(self, user_answer: str, correct_answer: str, api_key: str) -> bool:
        return judge_translation_parallel(user_answer, correct_answer, api_key)
    
    def get_result(self, task_id: str) -> Optional[bool]:
        if task_id in self.results:
            return self.results[task_id]
        
        if task_id in self.pending_tasks:
            future = self.pending_tasks[task_id]
            if future.done():
                try:
                    result = future.result(timeout=0)
                    self.results[task_id] = result
                    del self.pending_tasks[task_id]
                    return result
                except Exception as e:
                    print(f"获取判题结果失败: {e}")
                    self.results[task_id] = False
                    return False
        
        return None
    
    def wait_all(self):
        for task_id, future in list(self.pending_tasks.items()):
            try:
                result = future.result(timeout=120) 
                self.results[task_id] = result
            except Exception as e:
                print(f"判题任务{task_id}失败: {e}")
                self.results[task_id] = False
        
        self.pending_tasks.clear()
    
    def cleanup(self):
        if self.thread_pool:
            self.thread_pool.shutdown(wait=True)
            self.thread_pool = None

def learn_mode(words: List[Word]):
    clear_screen()
    print("=" * 50)
    print("学习模式：请浏览以下单词（按回车继续）")
    print("=" * 50)
    
    for i, w in enumerate(words, 1):
        phonetic_display = f" [{w.phonetic}]" if w.phonetic else ""
        example_display = f"\n   例句: {w.example}" if w.example else ""
        print(f"{i:3d}. {w.word}{phonetic_display} - {w.meaning}{example_display}")
        
        if i % 10 == 0 and i < len(words):
            input(f"\n已显示{i}/{len(words)}，按回车继续...")
            clear_screen()
            print("=" * 50)
            print("继续学习...")
            print("=" * 50)
    
    input(f"\n浏览结束（共{len(words)}个单词），按回车开始检测...")

def test_mode(words: List[Word], record: Dict, api_key: str, show_judge_results: bool = True) -> List[Tuple[Word, str, bool]]:

    results = []  
    total = len(words)
    
    word_pairs = []
    for w in words:
        word_pairs.append((w, "zh_to_en"))
        word_pairs.append((w, "en_to_zh"))
    
    random.shuffle(word_pairs)
    
    judge_manager = AsyncJudgeManager(api_key)
    judge_tasks = {}  
    task_counter = 0
    
    try:
        for idx, (word_info, mode) in enumerate(word_pairs, 1):
            word = word_info.word
            meaning = word_info.meaning
            
            if mode == "zh_to_en":
                clear_screen()
                print_progress(idx, len(word_pairs), prefix="进度：", suffix=f"中翻英")
                print(f"\n单词 {idx//2 + 1 if idx % 2 == 1 else idx//2}/{len(words)}")
                
                answer = input(f"\n中文：{meaning}\n请输入英文单词：").strip().lower()
                correct = word.lower()
                
                if answer == correct:
                    correct_flag = True
                    if show_judge_results:
                        print("✓ 正确！")
                    results.append((word_info, answer, True))
                else:
                    correct_flag = False
                    if show_judge_results:
                        print(f"✗ 错误，正确答案：{word}")
                    results.append((word_info, answer, False))
                    
                update_review_schedule(word, record, correct_flag)
                
            else: 
                clear_screen()
                print_progress(idx, len(word_pairs), prefix="进度：", suffix=f"英翻中")
                print(f"\n单词 {idx//2 if idx % 2 == 0 else idx//2 + 1}/{len(words)}")
                
                phonetic_display = f" [{word_info.phonetic}]" if word_info.phonetic else ""
                answer = input(f"\n英文：{word}{phonetic_display}\n请输入中文释义：").strip()
                
                task_id = f"task_{task_counter}"
                task_counter += 1
                judge_tasks[task_id] = (word_info, answer, meaning)
                judge_manager.submit_judge(task_id, answer, meaning)
                
                print("✓ 答案已提交，后台判题中...")
                print("  请继续下一个单词")
                

            pending_count = len(judge_tasks)
            if pending_count > 0:
                print(f"  等待判题: {pending_count}个")
            
            time.sleep(0.5) 
        
        print("\n等待判题任务完成...")
        judge_manager.wait_all()
        
        for task_id, (word_info, user_answer, correct_meaning) in judge_tasks.items():
            result = judge_manager.get_result(task_id)
            if result is None:
                result = False
            
            update_review_schedule(word_info.word, record, result)
            results.append((word_info, user_answer, result))
            
            if show_judge_results:
                if result:
                    print(f"[判题完成] {word_info.word}: ✓ 正确！")
                else:
                    print(f"[判题完成] {word_info.word}: ✗ 错误，正确答案：{correct_meaning}")
        
    finally:
        judge_manager.cleanup()
    
    return results

def generate_wrong_book(wrong_words: List[Tuple[Word, str, bool]], book_name: str) -> str:

    if not wrong_words:
        print("恭喜！本次没有错词。")
        return None
    
    error_words = [(w, ans) for w, ans, correct in wrong_words if not correct]
    
    if not error_words:
        print("恭喜！本次没有错词。")
        return None
    

    today = datetime.datetime.now().strftime('%Y-%m-%dT%H-%M-%S') 

    wrong_book_name = f"{book_name.split('.')[0]}_wrong_{today}.csv"
    csv_path = os.path.join(WRONG_BOOK_DIR, wrong_book_name)
    

    simple_path = os.path.join(WRONG_BOOK_DIR, f"{book_name.split('.')[0]}_wrong_simple_{today}.csv")
    with open(simple_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(["word", "meaning"])
        
        for w, _ in error_words:
            writer.writerow([w.word, w.meaning])
    
    print(f"错词表：{simple_path}（可用于重新测试）")
    return csv_path

def show_test_results(results: List[Tuple[Word, str, bool]]):
    clear_screen()
    print("=" * 50)
    print("测试结果汇总")
    print("=" * 50)
    
    total_questions = len(results)
    correct_count = sum(1 for _, _, correct in results if correct)
    wrong_count = total_questions - correct_count
    
    word_results = {}
    for word, answer, correct in results:
        if word.word not in word_results:
            word_results[word.word] = {"word_obj": word, "attempts": [], "correct": True}
        word_results[word.word]["attempts"].append((answer, correct))
        if not correct:
            word_results[word.word]["correct"] = False
    
    total_words = len(word_results)
    correct_words = sum(1 for data in word_results.values() if data["correct"])
    wrong_words = total_words - correct_words
    
    print(f"总答题数: {total_questions}")
    print(f"正确答题: {correct_count}")
    print(f"错误答题: {wrong_count}")
    print(f"正确率: {correct_count/total_questions*100:.1f}%")
    print()
    print(f"总单词数: {total_words}")
    print(f"完全正确单词: {correct_words}")
    print(f"有错误单词: {wrong_words}")
    print(f"单词正确率: {correct_words/total_words*100:.1f}%")
    print("=" * 50)
    
    if wrong_words > 0:
        print("\n错词详情：")
        wrong_list = [data for data in word_results.values() if not data["correct"]]
        for i, data in enumerate(wrong_list[:10], 1):
            word = data["word_obj"]
            attempts = data["attempts"]
            print(f"{i}. {word.word}")
            for j, (answer, correct) in enumerate(attempts, 1):
                status = "✓" if correct else "✗"
                print(f"   尝试{j}: {answer} [{status}]")
        
        if len(wrong_list) > 10:
            print(f"  还有{len(wrong_list)-10}个错词...")
    
    print("=" * 50)

def show_analysis(new_words: List[Word], review_words: List[Word], results: List[Tuple[Word, str, bool]]):
    clear_screen()
    print("=" * 50)
    print("学习分析")
    print("=" * 50)
    print(f"新学单词：{len(new_words)} 个")
    print(f"复习单词：{len(review_words)} 个")
    
    total_tested_words = len(set(w.word for w, _, _ in results))
    
    if total_tested_words > 0:
        word_results = {}
        for word, answer, correct in results:
            if word.word not in word_results:
                word_results[word.word] = {"correct": True}
            if not correct:
                word_results[word.word]["correct"] = False
        
        correct_words = sum(1 for data in word_results.values() if data["correct"])
        correct_rate = correct_words / total_tested_words * 100
        
        print(f"检测单词数：{total_tested_words} 个")
        print(f"单词正确率：{correct_rate:.1f}%")
    
    print("=" * 50)

def show_future_plan(record: Dict, book: List[Word], days: int = 7):
    clear_screen()
    print("=" * 50)
    print(f"未来{days}天复习计划")
    print("=" * 50)
    
    today = datetime.date.today()
    plan = {}
    
    for i in range(days):
        date = today + datetime.timedelta(days=i)
        plan[date.isoformat()] = []
    
    for word_info in book:
        word = word_info.word
        word_record = record.get("records", {}).get(word, {})
        next_review = word_record.get("next_review")
        
        if next_review in plan:
            plan[next_review].append(word)
    
    has_plan = False
    for date, words in sorted(plan.items()):
        if words:
            has_plan = True
            date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
            weekday = date_obj.strftime("%a")
            
            print(f"{date} ({weekday}): {len(words)}个单词")
            preview_words = words[:3]
            print(f"  示例: {', '.join(preview_words)}")
            if len(words) > 3:
                print(f"  还有{len(words)-3}个...")
            print()
    
    if not has_plan:
        print("未来7天内没有复习计划，太棒了！")
    
    print("=" * 50)
    input("按回车返回主菜单...")

def list_books(directory: str = BOOK_DIR):
    books = [f for f in os.listdir(directory) 
             if f.lower().endswith(('.csv', '.txt'))]
    
    return books

def main():
    if not DEEPSEEK_API_KEY:
        print("注意：未设置DeepSeek API密钥，英翻中判题将使用简单匹配。")
        print("如需更准确的判题，请设置环境变量 DEEPSEEK_API_KEY")
        print("或在代码中填写 DEEPSEEK_API_KEY 变量。\n")
    
    while True:
        clear_screen()
        print("=" * 50)
        print("英语单词默写系统")
        print("=" * 50)
        print("1. 开始今日学习")
        print("2. 复习所有到期单词")
        print("3. 查看未来复习计划")
        print("4. 查看学习统计")
        print("5. 管理词书")
        print("6. 测试错词本")
        print("7. 重置学习进度")
        print("8. 退出")
        print("=" * 50)
        
        choice = input("请选择：").strip()
        
        if choice == "1":
            handle_daily_learning()
            
        elif choice == "2":
            handle_review_all()
            
        elif choice == "3":
            handle_future_plan()
            
        elif choice == "4":
            handle_statistics()
            
        elif choice == "5":
            handle_book_management()
            
        elif choice == "6":
            handle_wrong_book_test()
            
        elif choice == "7":
            handle_reset_progress()
            
        elif choice == "8":
            print("再见！")
            break
            
        else:
            print("无效选择。")
            time.sleep(1)

def handle_daily_learning():
    books = list_books(BOOK_DIR)
    if not books:
        print(f"未在 {BOOK_DIR} 中找到词书（CSV或TXT文件）。")
        input("按回车返回...")
        return
    
    book_name = select_book(books, BOOK_DIR)
    if not book_name:
        return
    
    book_path = os.path.join(BOOK_DIR, book_name)
    book = load_book_csv(book_path)
    record = load_record(book_name)
    
    new_words, review_words = get_today_tasks(book, record)
    
    if not new_words and not review_words:
        print("今日没有任务，休息一下吧！")
        input("按回车返回...")
        return
    
    print(f"\n今日任务：新学 {len(new_words)} 个，复习 {len(review_words)} 个")
    
    confirm = input("是否开始？(y/n): ").strip().lower()
    if confirm != 'y':
        return
    
    learn_mode(new_words + review_words)
    
    results = test_mode(new_words + review_words, record, DEEPSEEK_API_KEY, show_judge_results=False)
    
    record["next_new_index"] = min(record.get("next_new_index", 0) + len(new_words), len(book))
    save_record(book_name, record)
    
    show_test_results(results)
    
    csv_path = generate_wrong_book(results, book_name)
    
    input("\n按回车返回主菜单...")

def handle_review_all():
    books = list_books(BOOK_DIR)
    if not books:
        print(f"未在 {BOOK_DIR} 中找到词书（CSV或TXT文件）。")
        input("按回车返回...")
        return
    
    book_name = select_book(books, BOOK_DIR)
    if not book_name:
        return
    
    book_path = os.path.join(BOOK_DIR, book_name)
    book = load_book_csv(book_path)
    record = load_record(book_name)
    
    review_words = get_all_review_words(book, record)
    
    if not review_words:
        print("当前没有需要复习的单词，太棒了！")
        input("按回车返回...")
        return
    
    print(f"\n共有 {len(review_words)} 个单词需要复习")
    

    confirm = input("是否开始复习？(y/n): ").strip().lower()
    if confirm != 'y':
        return
    
    learn_mode(review_words)
    
    results = test_mode(review_words, record, DEEPSEEK_API_KEY, show_judge_results=False)
    
    save_record(book_name, record)
    
    show_test_results(results)
    
    input("\n按回车返回主菜单...")

def handle_future_plan():
    books = list_books(BOOK_DIR)
    if not books:
        print(f"未在 {BOOK_DIR} 中找到词书（CSV或TXT文件）。")
        input("按回车返回...")
        return
    
    book_name = select_book(books, BOOK_DIR)
    if not book_name:
        return
    
    book_path = os.path.join(BOOK_DIR, book_name)
    book = load_book_csv(book_path)
    record = load_record(book_name)
    
    show_future_plan(record, book, days=7)

def handle_statistics():
    books = list_books(BOOK_DIR)
    if not books:
        print(f"未在 {BOOK_DIR} 中找到词书（CSV或TXT文件）。")
        input("按回车返回...")
        return
    
    book_name = select_book(books, BOOK_DIR)
    if not book_name:
        return
    
    book_path = os.path.join(BOOK_DIR, book_name)
    book = load_book_csv(book_path)
    record = load_record(book_name)
    
    clear_screen()
    print("=" * 50)
    print("学习统计")
    print("=" * 50)
    
    records = record.get("records", {})
    total_learned = len(records)
    total_correct = sum(r.get("correct_count", 0) for r in records.values())
    total_wrong = sum(r.get("wrong_count", 0) for r in records.values())
    total_reviews = total_correct + total_wrong
    
    print(f"词书总单词数: {len(book)}")
    print(f"已学习单词数: {total_learned}")
    print(f"学习进度: {total_learned/len(book)*100:.1f}%")
    print(f"总复习次数: {total_reviews}")
    
    if total_reviews > 0:
        accuracy = total_correct / total_reviews * 100
        print(f"历史正确率: {accuracy:.1f}%")
    
    if records:
        print("\n最近学习的单词:")
        sorted_words = sorted(records.items(), 
                             key=lambda x: x[1].get("last_review", ""), 
                             reverse=True)[:5]
        
        for word, data in sorted_words:
            last_review = data.get("last_review", "从未")
            strength = data.get("strength", 0)
            next_review = data.get("next_review", "未安排")
            print(f"  {word}: 上次复习 {last_review}, 记忆强度 {strength}/5, 下次复习 {next_review}")
    
    print("=" * 50)
    input("按回车继续...")

def handle_book_management():
    clear_screen()
    print("=" * 50)
    print("词书管理")
    print("=" * 50)
    print("1. 查看词书列表")
    print("2. 修改每日新学数量")
    print("3. 返回主菜单")
    print("=" * 50)
    
    choice = input("请选择：").strip()
    
    if choice == "1":
        books = list_books(BOOK_DIR)
        if books:
            print("\n词书列表：")
            for i, b in enumerate(books, 1):
                file_path = os.path.join(BOOK_DIR, b)
                size_kb = os.path.getsize(file_path) / 1024
                print(f"  {i:2d}. {b} ({size_kb:.1f} KB)")
        else:
            print("没有找到词书。")
        input("\n按回车继续...")
        
    elif choice == "2":
        books = list_books(BOOK_DIR)
        if not books:
            print("没有找到词书。")
            input("按回车继续...")
            return
        
        book_name = select_book(books, BOOK_DIR)
        if not book_name:
            return
        
        record = load_record(book_name)
        try:
            current = record.get("daily_new", DAILY_NEW_WORDS)
            new_daily = int(input(f"请输入每日新学单词数 (当前: {current}): "))
            if 1 <= new_daily <= 100:
                record["daily_new"] = new_daily
                save_record(book_name, record)
                print("设置已保存。")
            else:
                print("请输入1-100之间的整数。")
        except ValueError:
            print("输入无效。")
        input("按回车继续...")

def handle_wrong_book_test():
    books = list_books(WRONG_BOOK_DIR)
    if not books:
        print(f"未在 {WRONG_BOOK_DIR} 中找到错词本。")
        input("按回车返回...")
        return
    
    print("错词本列表：")
    for i, b in enumerate(books, 1):
        file_path = os.path.join(WRONG_BOOK_DIR, b)
        size_kb = os.path.getsize(file_path) / 1024
        print(f"  {i:2d}. {b} ({size_kb:.1f} KB)")
    
    while True:
        choice = input("\n请选择错词本编号 (或输入q返回): ").strip()
        if choice.lower() == 'q':
            return
        
        try:
            book_idx = int(choice) - 1
            if 0 <= book_idx < len(books):
                book_name = books[book_idx]
                break
            else:
                print("编号超出范围，请重新选择。")
        except ValueError:
            print("请输入有效的编号。")
    
    book_path = os.path.join(WRONG_BOOK_DIR, book_name)
    wrong_words = load_book_csv(book_path)
    
    if not wrong_words:
        print("错词本为空或格式错误。")
        input("按回车返回...")
        return
    
    print(f"加载错词本: {book_name}，共 {len(wrong_words)} 个单词")
    
    confirm = input("是否开始测试？(y/n): ").strip().lower()
    if confirm != 'y':
        return


    temp_record = {
        "book_name": book_name,
        "records": {},
        "next_new_index": 0,
        "daily_new": len(wrong_words)
    }
    
    learn_mode(wrong_words)
    
    results = test_mode(wrong_words, temp_record, DEEPSEEK_API_KEY, show_judge_results=False)
    
    show_test_results(results)
    
    input("\n按回车返回主菜单...")

def handle_reset_progress():
    books = list_books(BOOK_DIR)
    if not books:
        print(f"未在 {BOOK_DIR} 中找到词书（CSV或TXT文件）。")
        input("按回车返回...")
        return
    
    book_name = select_book(books, BOOK_DIR)
    if not book_name:
        return
    
    confirm = input("确定要重置学习进度吗？所有学习记录将被清除。(y/n): ").strip().lower()
    if confirm == 'y':
        record = {
            "book_name": book_name,
            "records": {},
            "next_new_index": 0,
            "daily_new": DAILY_NEW_WORDS
        }
        save_record(book_name, record)
        print("学习进度已重置。")
    
    input("按回车继续...")

def select_book(books: List[str], directory: str) -> Optional[str]:
    print("\n可选词书：")
    for i, b in enumerate(books, 1):
        file_path = os.path.join(directory, b)
        size_kb = os.path.getsize(file_path) / 1024
        print(f"  {i:2d}. {b} ({size_kb:.1f} KB)")
    
    while True:
        choice = input("\n请选择词书编号 (或输入q返回): ").strip()
        if choice.lower() == 'q':
            return None
        
        try:
            book_idx = int(choice) - 1
            if 0 <= book_idx < len(books):
                return books[book_idx]
            else:
                print("编号超出范围，请重新选择。")
        except ValueError:
            print("请输入有效的编号。")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n程序被用户中断。")
    except Exception as e:
        print(f"程序运行出错: {e}")
        import traceback
        traceback.print_exc()
        input("按回车退出...")