using System;
using System.IO;
using System.Threading.Tasks;
using Microsoft.Web.WebView2.Core;

// All checks run in a separate local profile; no real microphone, API or GPU speech request.
internal static class DesktopChecks {
    static async Task Until(CoreWebView2 view, string condition, string label) {
        for(int i=0;i<150;i++) {
            if (await view.ExecuteScriptAsync("Boolean(" + condition + ")") == "true") {
                File.AppendAllText(Path.Combine(Program.Report,"checks.txt"),"OK  " + label + "\r\n",Program.Utf8);
                return;
            }
            await Task.Delay(160);
        }
        string state = await view.ExecuteScriptAsync("document.body.innerText.slice(0,2200)");
        await Capture(view, "failure.png");
        throw new Exception("窗口自检失败 · " + label + " " + state);
    }
    static async Task Capture(CoreWebView2 view, string file) {
        using (var f = File.Create(Path.Combine(Program.Report,file)))
            await view.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,f);
    }
    static async Task Say(CoreWebView2 view, string text) {
        await view.ExecuteScriptAsync("(()=>{let t=document.querySelector('#draft');t.value='" + text +
            "';t.dispatchEvent(new Event('input'));document.querySelector('#composer').requestSubmit()})()");
    }
    static async Task Pose(CoreWebView2 view, string clip, string name, bool capture) {
        const string data = "document.querySelector('#avatar').dataset";
        await view.ExecuteScriptAsync("document.querySelector('.lab-pose').click();" +
            "[...document.querySelectorAll('.lab-options button')].find(b=>b.textContent==='" + name + "').click()");
        await Until(view, "((d)=>d.transition==='" + clip + "' && d.player==='video')(" + data + ")",
            "Playing pose video " + clip);
        if (capture) {
            await Task.Delay(440);
            await Capture(view, "PoseMid.png");
              if (clip=="CE" && Environment.GetEnvironmentVariable("AMADEUS_CHECK_FACES")=="1") {
                  await Task.Delay(210);
                  await Capture(view, "HandAcrossFace.png");
              }
        }
        await Until(view, "((d)=>d.pose==='" + clip[1] + "' && d.player==='live2d' && !d.transition" +
            " && d.lastVideo==='" + clip + "')(" + data + ")", "Live2D resumed after " + clip);
        if (capture) {
            await Task.Delay(180);
            await Capture(view, "PoseEnd.png");
        }
    }
    public static async Task Run(CoreWebView2 view, Action simulateCrash) {
        File.WriteAllText(Path.Combine(Program.Report,"checks.txt"),DateTime.Now + "\r\n",Program.Utf8);
        await Until(view, "document.body.classList.contains('ready') && !document.querySelector('#offline').hidden", "Desktop IPC ready and no model credentials");
        await Until(view, "document.querySelector('#loading').hidden && document.querySelector('.lab-switch')", "3D Lab and Live2D");
        await Until(view, "document.querySelector('#camera').getAttribute('aria-pressed')==='false' && " +
            "document.querySelector('#cameraPreview').hidden && !document.querySelector('#cameraVideo').srcObject",
            "Camera starts off with no media stream");
        await Until(view, "document.querySelector('#sample time').textContent==='0:03'", "Voice sample decoded");
        await Task.Delay(900);
        bool existing = await view.ExecuteScriptAsync("document.querySelector('#thread').innerText.includes('桌面测试')") == "true";
        if (!existing) await Capture(view, "Amadeus.png");
        await Until(view, "document.querySelector('#avatar').dataset.pose==='C'", "Initial crossed pose");
        if (Environment.GetEnvironmentVariable("AMADEUS_CHECK_FACES") == "1") {
            await view.ExecuteScriptAsync(
                "window.beforeFaceTest=document.querySelector('#thread').innerText;" +
                "document.querySelector('.lab-pose').click();document.querySelector('.lab-faces').click()");
            foreach (string face in new [] {"doubt","startle","stars","sweat","blush","wink"}) {
                await Until(view, "document.querySelector('#avatar').dataset.face==='" + face +
                    "' && !document.querySelector('#captions').hidden", "Facial cue " + face);
                await Task.Delay(face=="wink" ? 130 : 240);
                await Capture(view,"Face-"+face+".png");
            }
            await Until(view, "document.querySelector('#captions').hidden && " +
                "document.querySelector('#avatar').dataset.face==='neutral' && " +
                "document.querySelector('#avatar').dataset.pose==='C' && !document.querySelector('#avatar').dataset.transition && " +
                "window.beforeFaceTest===document.querySelector('#thread').innerText", "Preview settled without a message");
        }
        await Pose(view, "CE", "扶额叹气", true);
        await Pose(view, "EA", "垂手", false);
        await Pose(view, "AC", "抱胸", false);
        await view.ExecuteScriptAsync("document.querySelector('.lab-switch').click()");
        await Until(view,"document.querySelector('#stage').classList.contains('walking')", "Enter Lab");
        await view.ExecuteScriptAsync("document.querySelector('#camera').click()");
        await Until(view, "document.querySelector('#toast').textContent.includes('支持图片输入') && " +
            "!document.querySelector('#cameraConsent').open && !document.querySelector('#cameraVideo').srcObject",
            "Camera stays off without a model in Lab");
        await view.ExecuteScriptAsync("document.querySelector('#toast').hidden=true");
        await Task.Delay(1700);
        if (!existing) await Capture(view,"Lab.png");
        // Optional longer pass through the remaining directed edges in the Lab.
        if (Environment.GetEnvironmentVariable("AMADEUS_CHECK_ALL_POSES") == "1") {
            string[] poses = {"垂手","扶腰","抱胸","整理领带","扶额叹气"};
            const string route = "CDEBCBDABAEDCADBEC";
            for (int i=1; i<route.Length; i++) {
                string code = route.Substring(i-1,2);
                await Pose(view,code,poses[route[i]-'A'],false);
                if (code == "AD") await Capture(view,"LabTie.png");
            }
        }
        await view.ExecuteScriptAsync("document.querySelector('.lab-switch').click()");
        await Until(view,"!document.querySelector('#stage').classList.contains('walking')","Return to call");
        if (!existing) {
            await Say(view, "我叫小林，我喜欢红茶。");
            await Until(view,"document.querySelector('#thread').innerText.includes('已记住')", "Save via UI");
            await Say(view, "上次熬到凌晨三点，终于把声音调对了。");
            await Until(view,"document.querySelector('#thread').innerText.split('已记住').length >= 3", "Record whole episode");
            await view.ExecuteScriptAsync("document.querySelector('#new').click()");
            await Until(view, "!document.querySelector('#intro').hidden", "New session");
            await Say(view, "桌面测试，你还记得我叫什么吗？");
            await Until(view, "document.querySelector('#thread').innerText.includes('我叫小林')", "Cross-session recall");
        } else {
            await Until(view,"document.querySelector('#thread').innerText.includes('桌面测试')","History persisted after process restart");
        }
        await view.ExecuteScriptAsync("document.querySelector('[data-page=memory]').click()");
        await Until(view,"document.querySelector('#records').innerText.includes('我叫小林') && document.querySelector('#records').innerText.includes('红茶')", "Native app memory browser");
        await Until(view,"!document.querySelector('#semantic').disabled && document.querySelector('#memoryModel').innerText.includes('Qwen3')", "Bundled Qwen3 CPU runtime");
        await view.ExecuteScriptAsync("document.querySelector('#consolidate').click()");
        await Until(view,"document.querySelector('#indexed').innerText.includes('3 / 3') && document.querySelector('#analysis').innerText.includes('本地整理完成')","Complete local vector index");
        await view.ExecuteScriptAsync("document.querySelector('#semantic').click();(()=>{let t=document.querySelector('#search');t.value='那次通宵解决了哪个问题？';t.dispatchEvent(new Event('input'))})()");
        await Until(view,"document.querySelector('#records .record')?.innerText.includes('凌晨三点') && !document.querySelector('#records').innerText.includes('红茶')", "Paraphrased recall via embedded Q8 model");
        await Capture(view,"Memory.png");
        await view.ExecuteScriptAsync("document.querySelector('[data-page=settings]').click()");
        await Until(view,"!document.querySelector('#settings').hidden && document.querySelector('#asr').innerText.includes('就绪')", "Bundled ASR ready");
        File.AppendAllText(Path.Combine(Program.Report,"checks.txt"),await view.ExecuteScriptAsync("document.querySelector('#tts').innerText") + "\r\n",Program.Utf8);
        await Capture(view,"Settings.png");
        if (!existing) {
            await view.ExecuteScriptAsync("document.querySelector('#style [name=reply_length][value=short]').click()");
            await Until(view,"document.querySelector('#styleStatus').textContent.includes('已保存')",
                "Local conversation preferences saved");
            await Capture(view, "Style.png");
        } else {
            await Until(view,"document.querySelector('#style [name=reply_length][value=short]').checked",
                "Response style persisted across restarts");
        }
        await view.ExecuteScriptAsync("document.querySelector('#testApi').click()");
        await Until(view,"document.querySelector('#apiResult').textContent.includes('请先填写') && !document.querySelector('#testApi').disabled",
            "API test validates empty settings without saving");
        await view.ExecuteScriptAsync("document.querySelector('#api [name=model]').dispatchEvent(new Event('input',{bubbles:true}))");
        await Until(view,"document.querySelector('#apiResult').hidden", "Editing invalidates connection result");
        bool contacted = await view.ExecuteScriptAsync("!!document.querySelector('#thread .proactive .msg')") == "true";
        await view.ExecuteScriptAsync("document.querySelector('[data-page=plan]').click()");
        await Until(view, "!document.querySelector('#plan').hidden", "Contact controls ready");
        if (!contacted) {
            await view.ExecuteScriptAsync(@"(() => {
                const form=document.querySelector('#behavior'), f=form.elements;
                if(!f.proactive.checked) f.proactive.click();
                if(!f.background.checked) f.background.click();
                f.topic_mode.value='mixed';
                f.idle.value=10;
                f.quiet_from.value=f.quiet_to.value=0;
                form.requestSubmit();
            })()");
            await Until(view, "!document.querySelector('#snooze').hidden", "Opt in to idle topics via IPC");
            await Capture(view,"Contact.png");
        } else {
            await Until(view, "document.querySelector('#behavior [name=proactive]').checked && " +
                "document.querySelector('#contactState').innerText.includes('等待你的回复')",
                "No repeat after restart while awaiting reply");
        }
        await view.ExecuteScriptAsync("document.querySelector('[data-page=chat]').click()");
        await Until(view, "document.querySelectorAll('#thread .assistant.proactive .msg').length===1 && " +
            "!document.querySelector('#thread .proactive .replay')",
            "One local memory follow-up with no model credentials");
        if (!contacted) {
            await Task.Delay(800);
            await Capture(view,"Proactive.png");
            await Until(view, "!document.querySelector('#startTopic').disabled", "Ready to start a new topic");
            await view.ExecuteScriptAsync("document.querySelector('#startTopic').click()");
            await Until(view, "document.querySelector('#thread .invited .msg') && " +
                "document.querySelector('#thread .invited .msg').textContent !== document.querySelector('#thread .proactive .msg').textContent",
                "Invited a different memory without a fake user turn");
            await Until(view, "[...document.querySelectorAll('#thread .assistant .msg')].some(m => m.textContent.includes('红茶'))",
                "One opening refers to the saved preference");
        }
        await view.ExecuteScriptAsync("document.querySelector('#draft').value='未发送的草稿'");
        simulateCrash();
        await Until(view, "!document.body.classList.contains('ready')", "Lost engine detected");
        await Until(view, "document.body.classList.contains('ready') && " +
            "document.querySelector('#thread').innerText.includes('桌面测试') && " +
            "document.querySelectorAll('#thread .assistant.proactive .msg').length===1 && " +
            "!document.querySelector('#cameraVideo').srcObject && " +
            "document.querySelector('#mic').getAttribute('aria-pressed')==='false' && " +
            "document.querySelector('#draft').value==='未发送的草稿' && " +
            "!document.querySelector('#thread').innerText.includes('未发送的草稿')",
            "Recovered engine, same conversation and draft, no media or duplicate delivery");
    }
}
