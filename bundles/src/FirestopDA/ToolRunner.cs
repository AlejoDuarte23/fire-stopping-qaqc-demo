using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Autodesk.Revit.DB;

namespace FirestopDA
{
    /// <summary>
    /// Runs the tool calls listed in tasks.json against a document and returns result.json text.
    ///
    /// tasks.json:  { "calls": [ { "tool": "find_penetrations", "args": { "tolerance_mm": 25 } }, ... ] }
    ///              or a single call: { "tool": "...", "args": { ... } }
    /// result.json: { "ok": true, "toolkit": "...", "model": {...}, "results": [ { "tool", "args", "ok", "seconds", "result" } ] }
    ///
    /// All tools are read-only: the job never changes or saves the model.
    /// </summary>
    public static class ToolRunner
    {
        public const string Version = "0.1.0";
        public const int MaxCalls = 50;

        static readonly Dictionary<string, Func<Document, JsonObject, JsonObject>> Tools = new()
        {
            ["get_model_info"] = ModelTools.GetModelInfo,
            ["list_parameters"] = ModelTools.ListParameters,
            ["summarize_parameter"] = ModelTools.SummarizeParameter,
            ["find_elements"] = ModelTools.FindElements,
            ["get_element"] = ModelTools.GetElement,
            ["find_penetrations"] = Penetrations.FindPenetrations,
            ["get_penetration"] = Penetrations.GetPenetration,
        };

        public static IEnumerable<string> ToolNames => Tools.Keys;

        /// <summary>Entry point used by the Design Automation app and by the local test.</summary>
        public static string RunJson(Document doc, string tasksJson)
        {
            var total = Stopwatch.StartNew();
            var output = new JsonObject
            {
                ["toolkit"] = "FirestopDA " + Version,
                ["model"] = new JsonObject { ["title"] = doc.Title, ["revit_version"] = doc.Application.VersionNumber },
                ["available_tools"] = new JsonArray(Tools.Keys.Select(k => (JsonNode)k).ToArray()),
            };
            JsonArray calls;
            try
            {
                calls = ParseCalls(tasksJson);
            }
            catch (Exception ex)
            {
                output["ok"] = false;
                output["error"] = "tasks.json: " + ex.Message;
                return output.ToJsonString(new JsonSerializerOptions { WriteIndented = true });
            }

            var results = new JsonArray();
            int failed = 0;
            foreach (JsonNode node in calls)
            {
                var call = node as JsonObject ?? new JsonObject();
                string tool = call["tool"]?.ToString();
                JsonObject args = call["args"] as JsonObject ?? new JsonObject();
                var item = new JsonObject { ["tool"] = tool, ["args"] = args.DeepClone() };
                var sw = Stopwatch.StartNew();
                JsonObject res;
                if (tool == null || !Tools.TryGetValue(tool, out var fn))
                    res = new JsonObject { ["ok"] = false, ["error"] = $"unknown tool '{tool}'. Available: {string.Join(", ", Tools.Keys)}" };
                else
                {
                    try { res = fn(doc, args); }
                    catch (Exception ex) { res = new JsonObject { ["ok"] = false, ["error"] = $"{ex.GetType().Name}: {ex.Message}" }; }
                }
                bool ok = res["ok"] is JsonNode okNode && okNode.GetValue<bool>();
                if (!ok) failed++;
                item["ok"] = ok;
                item["seconds"] = Math.Round(sw.Elapsed.TotalSeconds, 2);
                item["result"] = res;
                results.Add(item);
                Console.WriteLine($"FirestopDA: {tool} ok={ok} {sw.Elapsed.TotalSeconds:0.0}s");
            }
            output["ok"] = failed == 0;
            output["calls"] = calls.Count;
            output["failed"] = failed;
            output["seconds"] = Math.Round(total.Elapsed.TotalSeconds, 1);
            output["results"] = results;
            return output.ToJsonString(new JsonSerializerOptions { WriteIndented = true });
        }

        static JsonArray ParseCalls(string text)
        {
            JsonNode root = JsonNode.Parse(string.IsNullOrWhiteSpace(text) ? "{}" : text)
                            ?? throw new ArgumentException("empty document");
            JsonArray calls = root is JsonArray a ? a
                : root["calls"] is JsonArray c ? c
                : root["tool"] != null ? new JsonArray(root.DeepClone())
                : new JsonArray(new JsonObject { ["tool"] = "get_model_info" });   // nothing asked: orient
            if (calls.Count > MaxCalls) throw new ArgumentException($"at most {MaxCalls} calls per job (got {calls.Count})");
            return (JsonArray)calls.DeepClone();
        }
    }
}
