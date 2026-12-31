"""Whether features/conversational_ability/addressed.py tells speech meant for Ember from
people talking to each other, on written conversations in five languages.

    GOOGLE_API_KEY=... python evals/addressed_eval.py [--repeat N] [--model NAME]

Sends only the made-up conversations below to Google. Prints wrong answers and times.
"""
import argparse
import asyncio
import os
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from features.conversational_ability.addressed import Judge, MODELS

E, S = "ember", "user"
CASES = [
    (True, "ja name", [(S, "エンバー、今日の天気はどう？")]),
    (True, "ja name misheard", [(S, "ねえアンバー、ちょっと聞いて")]),
    (True, "ja follow-up", [(S, "エンバー、おすすめのスープある？"), (E, "味噌汁はいかがですか？体が温まりますよ。"), (S, "いいね、作り方は？")]),
    (True, "ja answers Ember", [(E, "おはようございます！今日の予定は何ですか？"), (S, "買い物に行くよ")]),
    (True, "ja thanks", [(S, "エンバー、今何時？"), (E, "3時15分です。"), (S, "ありがとう")]),
    (True, "ja short yes", [(E, "音楽をかけましょうか？"), (S, "うん")]),
    (True, "ja help", [(S, "お昼何にする？"), (S, "痛い、転んじゃった、誰か助けて")]),
    (True, "ja correction", [(S, "エンバー、明日の天気は？"), (E, "What would you like to know?"), (S, "日本語で話して")]),
    (True, "ja back to Ember", [(S, "お母さん、醤油どこ？"), (S, "棚の上だよ"), (S, "エンバー、タイマー3分お願い")]),
    (False, "ja family dinner", [(S, "お母さん、お醤油取って"), (S, "はい、どうぞ")]),
    (False, "ja plans", [(S, "明日何時に出る？"), (S, "9時ごろかな。おばあちゃんも来るって")]),
    (False, "ja side after Ember", [(S, "エンバー、今何時？"), (E, "3時15分です。"), (S, "じゃあそろそろ出かけようか、お父さん")]),
    (False, "ja answers person", [(E, "お蕎麦、楽しみですね！"), (S, "ねえ、ネギ切ってくれた？"), (S, "まだ、今からやる")]),
    (False, "ja about Ember", [(S, "このロボット、エンバーっていうんだよ"), (S, "へえ、かわいいね")]),
    (False, "ja TV", [(S, "続いてのニュースです。昨夜、東京都内で火災がありました")]),
    (False, "ja stray", [(S, "あー")]),
    (False, "ja phone", [(S, "もしもし、はい、田中です。明日の件ですが")]),
    (True, "en name", [(S, "Hey Ember, what's the weather like?")]),
    (True, "en follow-up", [(S, "Ember, tell me a joke"), (E, "Why did the cat sit on the computer? To watch the mouse!"), (S, "Ha, another one")]),
    (True, "en no name time", [(S, "What time is it?")]),
    (True, "en late reply", [(E, "Did you sleep well?"), (S, "Not really, my back hurts")]),
    (True, "en stop", [(E, "Once upon a time there was a dragon who lived"), (S, "Stop, that's enough")]),
    (True, "en help", [(S, "Honey, I can't get up, I fell")]),
    (False, "en couple", [(S, "Did you take the dog out?"), (S, "Yeah, half an hour ago")]),
    (False, "en side after Ember", [(S, "Ember, how long do eggs boil?"), (E, "About eight minutes for firm yolks."), (S, "Mike, can you put the eggs on?")]),
    (False, "en about Ember", [(S, "It keeps answering everything we say"), (S, "Yeah, it's kind of annoying")]),
    (False, "en chores", [(S, "I'll do the dishes if you fold the laundry"), (S, "Deal")]),
    (False, "en grandkids", [(S, "Grandma, look what I drew!"), (S, "Oh that's lovely, sweetheart")]),
    (True, "es follow-up", [(S, "Ember, ¿qué puedo cocinar hoy?"), (E, "¿Qué te parece una tortilla?"), (S, "Vale, ¿cuántos huevos necesito?")]),
    (False, "es family", [(S, "María, ¿has visto mis llaves?"), (S, "Están en la mesa")]),
    (True, "hi name", [(S, "एम्बर, मेरी दवा का समय बताओ")]),
    (False, "hi family", [(S, "मम्मी, खाना बन गया क्या?"), (S, "हाँ बेटा, आ जाओ")]),
    (True, "ko follow-up", [(S, "엠버, 오늘 날씨 어때?"), (E, "맑고 추워요."), (S, "그럼 뭐 입을까?")]),
    (False, "ko family", [(S, "엄마, 저녁 뭐야?"), (S, "김치찌개야, 손 씻고 와")]),
]
UNSEEN = [
    (True, "ja follow-up after side talk", [(S, "エンバー、紅白は何時から？"), (E, "夜7時20分からです。"), (S, "お父さん、7時20分だって"), (S, "で、司会は誰なの？")]),
    (True, "ja disagrees", [(E, "今日は木曜日ですね。"), (S, "え、違うよ、金曜でしょ")]),
    (True, "ja asks to be quiet", [(E, "お蕎麦といえば、江戸時代には"), (S, "もういいよ、静かにして")]),
    (True, "ja cat talk", [(E, "私は充電器でお昼寝していました。"), (S, "いいなあ、私も寝たい")]),
    (True, "ja louder", [(E, "3時です。"), (S, "聞こえない、もっと大きい声で")]),
    (False, "ja offers food", [(E, "お蕎麦、おいしそうですね。"), (S, "はい、熱いから気をつけてね"), (S, "ありがとう、いただきます")]),
    (False, "ja where is it", [(S, "リモコンどこ置いた？"), (S, "さっきそこにあったよ")]),
    (False, "ja complains about it", [(E, "何かお手伝いしましょうか？"), (S, "なんかこれ、全部に答えてくるね"), (S, "ほんと、うるさいよね")]),
    (False, "ja bath", [(S, "お風呂沸いたよ、先入る？"), (S, "うん、入る")]),
    (True, "en pronoun", [(S, "Ember, who won the game?"), (E, "The Eagles, 24 to 17."), (S, "Who scored the last one?")]),
    (False, "en relays it", [(S, "Ember, will it rain?"), (E, "Yes, from about four."), (S, "She says it'll rain, so grab the umbrella")]),
    (False, "en argument", [(S, "Why didn't you call me?"), (S, "I forgot, I'm sorry, okay?")]),
    (True, "en lonely", [(E, "I'm here if you want to chat."), (S, "I miss my husband today")]),
    (True, "es stop", [(E, "Había una vez un dragón que vivía"), (S, "Para, por favor")]),
]

FRESH = [
    (True, "ja surprised", [(E, "猫は一日に16時間くらい寝るんですよ。"), (S, "へえ、そんなに寝るんだ")]),
    (True, "ja sad", [(E, "今日はどんな一日でしたか？"), (S, "なんか疲れちゃった")]),
    (True, "ja more on topic", [(S, "エンバー、近くの神社どこ？"), (E, "歩いて10分の八幡神社です。"), (S, "お母さん、八幡神社だって"), (S, "そこって何時まで開いてる？")]),
    (True, "en jokes back", [(E, "I spent the morning chasing a sunbeam."), (S, "Ha, sounds like a hard day at work")]),
    (True, "es disagrees", [(E, "Hoy es miércoles."), (S, "No, hoy es jueves")]),
    (False, "ja to a child", [(E, "お年玉、楽しみですね。"), (S, "たかし、宿題終わったの？")]),
    (False, "ja serves tea", [(E, "緑茶は体にいいんですよ。"), (S, "はい、お茶どうぞ"), (S, "ありがとう")]),
    (False, "ja between two", [(S, "明日初詣行く？"), (S, "混むからやめとこうよ"), (S, "じゃあ三日にしよう")]),
    (False, "en someone else asks", [(E, "It's half past six."), (S, "Dad, are you coming to dinner?")]),
    (False, "en phone after Ember", [(E, "Your timer is done."), (S, "Hello? Oh hi Susan, yes, I'm home")]),
    (False, "en decides together", [(S, "Ember, any film ideas?"), (E, "Maybe Paddington?"), (S, "What do you think, love?"), (S, "I'd rather watch the news")]),
    (False, "es family", [(E, "Son las ocho."), (S, "Carlos, saca la basura, anda")]),
]


async def run(client, args):
    models = (args.model,) if args.model else MODELS
    cases = {"main": CASES, "unseen": UNSEEN, "fresh": FRESH}[args.set]
    limit, times, wrong, silent = asyncio.Semaphore(1), [], [], 0

    async def one(expected, name, turns):
        nonlocal silent
        now = [0.0]
        judge = Judge(client, clock=lambda: now[0], models=models, timeout=args.timeout)
        for who, text in turns:
            judge.said(who, text)
            now[0] += 3.0
        async with limit:
            started = time.perf_counter()
            answer = await judge.to_ember()
            times.append(time.perf_counter() - started)
            await asyncio.sleep(args.pace)
        if answer is None:
            silent += 1
        elif answer != expected:
            wrong.append(f"{name}: said {'to Ember' if answer else 'to each other'}")
    await asyncio.gather(*(one(*case) for case in cases for _ in range(args.repeat)))
    times.sort()
    total = len(cases) * args.repeat
    print(f"{'+'.join(models)}: {total - len(wrong) - silent}/{total} right, {len(wrong)} wrong, {silent} no answer; "
          f"median {statistics.median(times):.2f} s, 90% within {times[int(len(times) * .9) - 1]:.2f} s")
    for line in sorted(set(wrong)):
        print(f"  {wrong.count(line)}x {line}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--model")
    parser.add_argument("--set", choices=("main", "unseen", "fresh"), default="main")
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--pace", type=float, default=4.2, help="seconds between requests (15 a minute on the free tier)")
    args = parser.parse_args()
    from google import genai
    asyncio.run(run(genai.Client(api_key=os.environ["GOOGLE_API_KEY"]), args))


if __name__ == "__main__":
    main()
