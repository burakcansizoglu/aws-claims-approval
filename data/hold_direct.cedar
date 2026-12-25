forbid (
    principal,
    action == AWS::Context::Action::"PublishChangeSet",
    resource is AWS::Context::ChangeSet
)
when { resource has generatedBy && resource.generatedBy == AWS::Context::Activity::"DIRECT_MODIFICATION" };
