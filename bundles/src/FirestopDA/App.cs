using System;
using System.IO;
using Autodesk.Revit.ApplicationServices;
using Autodesk.Revit.DB;
using DesignAutomationFramework;

namespace FirestopDA
{
    /// <summary>
    /// Design Automation entry point. The work item downloads the model (engine input) and tasks.json into the
    /// working folder; this app runs the requested tools and writes result.json there. The model is not saved.
    /// </summary>
    public class App : IExternalDBApplication
    {
        public const string TasksFile = "tasks.json";
        public const string ResultFile = "result.json";

        public ExternalDBApplicationResult OnStartup(ControlledApplication app)
        {
            DesignAutomationBridge.DesignAutomationReadyEvent += OnReady;
            return ExternalDBApplicationResult.Succeeded;
        }

        public ExternalDBApplicationResult OnShutdown(ControlledApplication app)
        {
            DesignAutomationBridge.DesignAutomationReadyEvent -= OnReady;
            return ExternalDBApplicationResult.Succeeded;
        }

        void OnReady(object sender, DesignAutomationReadyEventArgs e)
        {
            string wd = Directory.GetCurrentDirectory();
            string resultPath = Path.Combine(wd, ResultFile);
            try
            {
                Document doc = e.DesignAutomationData?.RevitDoc ?? throw new InvalidOperationException("RevitDoc is null");
                string tasksPath = Path.Combine(wd, TasksFile);
                string tasks = File.Exists(tasksPath) ? File.ReadAllText(tasksPath) : "{}";
                Console.WriteLine($"FirestopDA {ToolRunner.Version}: model '{doc.Title}', tasks {(File.Exists(tasksPath) ? "found" : "missing")}");
                File.WriteAllText(resultPath, ToolRunner.RunJson(doc, tasks));
                // tool-level errors are reported inside result.json; the job itself succeeded
                e.Succeeded = true;
            }
            catch (Exception ex)
            {
                Console.WriteLine("FirestopDA ERROR: " + ex);
                File.WriteAllText(resultPath, "{\"ok\": false, \"error\": " +
                                              System.Text.Json.JsonSerializer.Serialize(ex.GetType().Name + ": " + ex.Message) + "}");
                e.Succeeded = false;
            }
        }
    }
}
