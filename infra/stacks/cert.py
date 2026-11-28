"""TLS certificate for the distribution's custom domain (us-east-1). DESIGN.md §10.4, D76.

CloudFront only takes ACM certificates from us-east-1. The domain's DNS is not in Route 53, so the
certificate is validated by DNS by hand: while the stack is being created, ACM shows a CNAME record
(``aws acm describe-certificate --region us-east-1``), and the stack finishes once that record exists.
"""

from aws_cdk import CfnOutput, Stack
from aws_cdk import aws_certificatemanager as acm
from constructs import Construct


class CertStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, domain_name: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        cert = acm.Certificate(
            self,
            "Certificate",
            domain_name=domain_name,
            validation=acm.CertificateValidation.from_dns(),  # no hosted zone: the record is added by hand
        )
        self.certificate_arn = cert.certificate_arn
        CfnOutput(self, "CertificateArn", value=cert.certificate_arn)
